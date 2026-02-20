/**
 * VoiceInterface
 *
 * Joins the Daily.co room created by the backend and renders:
 *  - A microphone button (mute / unmute)
 *  - A visual audio-level indicator
 *  - Agent speaking status
 *  - An "End Session" button
 *
 * Audio from the Pipecat bot (remote participant) is played automatically
 * by the Daily SDK when we subscribe to the audio track.
 */

import React, { useEffect, useRef, useState, useCallback, memo } from "react";
import {
  useDaily,
  useLocalSessionId,
  useParticipantIds,
  useAudioTrack,
  useAudioLevelObserver,
  useMeetingState,
  useAppMessage,
} from "@daily-co/daily-react";

// ─── Remote audio player ──────────────────────────────────────────────────────

const RemoteAudio = memo(function RemoteAudio({ participantId }) {
  const audioRef = useRef(null);
  const audioTrack = useAudioTrack(participantId);

  useEffect(() => {
    if (audioRef.current && audioTrack?.persistentTrack) {
      const currentTrack = audioRef.current.srcObject?.getTracks()[0];
      if (currentTrack !== audioTrack.persistentTrack) {
        audioRef.current.srcObject = new MediaStream([audioTrack.persistentTrack]);
      }
    }
  }, [audioTrack]);

  return <audio ref={audioRef} autoPlay playsInline />;
});

// ─── Audio ring (agent speaking indicator) ───────────────────────────────────

function AudioLevelRing({ active }) {
  return (
    <div className={`audio-ring ${active ? "audio-ring--active" : ""}`}>
      <div className="audio-ring__inner" />
    </div>
  );
}

// ─── Mic bar visualiser ───────────────────────────────────────────────────────

function MicBar({ audioLevel, muted }) {
  // Base height multipliers give a natural wave shape across the 5 bars
  const multipliers = [0.4, 0.7, 1.0, 0.7, 0.4];
  return (
    <div className="mic-bar-group">
      {multipliers.map((mult, i) => (
        <div
          key={i}
          className={`mic-bar ${muted ? "mic-bar--muted" : "mic-bar--active"}`}
          style={{
            height: muted ? "8px" : `${Math.max(8, audioLevel * mult * 48)}px`,
          }}
        />
      ))}
    </div>
  );
}

// ─── Main component ───────────────────────────────────────────────────────────

export default function VoiceInterface({ onEnd, onTranscript, onAssistantStream }) {
  const daily = useDaily();
  const localSessionId = useLocalSessionId();
  const remoteIds = useParticipantIds({ filter: "remote" });
  const meetingState = useMeetingState();

  const [muted, setMuted] = useState(false);
  const [agentSpeaking, setAgentSpeaking] = useState(false);
  const [error, setError] = useState(null);
  const [micPermission, setMicPermission] = useState("unknown");
  const [audioLevel, setAudioLevel] = useState(0);

  // ── Audio level via Daily's native observer ─────────────────────────────
  useAudioLevelObserver(
    localSessionId,
    useCallback((volume) => setAudioLevel(muted ? 0 : volume), [muted]),
  );

  // ── Mic permission detection ────────────────────────────────────────────
  useEffect(() => {
    navigator.permissions
      ?.query({ name: "microphone" })
      .then((status) => {
        setMicPermission(status.state);
        status.onchange = () => setMicPermission(status.state);
      })
      .catch(() => {});
  }, []);

  // ── Track when the bot is speaking ──────────────────────────────────────
  useEffect(() => {
    if (!daily) return;

    const onActiveSpeakerChange = (event) => {
      const speakerId = event?.activeSpeaker?.peerId;
      // If the active speaker is NOT our local session, the bot is speaking
      setAgentSpeaking(speakerId && speakerId !== localSessionId);
    };

    daily.on("active-speaker-change", onActiveSpeakerChange);
    return () => daily.off("active-speaker-change", onActiveSpeakerChange);
  }, [daily, localSessionId]);

  // ── Accumulate streaming bot text ────────────────────────────────────────
  const botTextRef = useRef("");

  // ── Capture transcript messages from Daily app-messages ─────────────────
  useAppMessage({
    onAppMessage: useCallback(
      (event) => {
        const msg = event.data;
        if (!msg?.type) return;

        if (msg.type === "user-transcription" && msg.data?.final === true) {
          // Final STT result for the user's turn
          onTranscript("user", msg.data.text);
        } else if (msg.type === "bot-llm-text" && msg.data?.text) {
          // Accumulate streaming LLM chunks and show live
          botTextRef.current += msg.data.text;
          onAssistantStream(botTextRef.current);
        } else if (msg.type === "bot-llm-stopped") {
          // LLM done — reset accumulator for next turn
          botTextRef.current = "";
        }
      },
      [onTranscript, onAssistantStream],
    ),
  });

  // ── Mute toggle ──────────────────────────────────────────────────────────
  const toggleMute = useCallback(() => {
    if (!daily) return;
    daily.setLocalAudio(muted);
    setMuted((prev) => !prev);
  }, [daily, muted]);

  // ── End session ──────────────────────────────────────────────────────────
  const handleEnd = useCallback(() => {
    onEnd(); // App.jsx handles leave + destroy + DELETE
  }, [onEnd]);

  // ── Mic status label ─────────────────────────────────────────────────────
  function getMicStatusLabel() {
    if (micPermission === "denied")
      return "Microphone blocked — check browser settings";
    if (muted) return "Microphone muted";
    if (audioLevel > 0.05) return "Mic active · speaking detected";
    return "Mic active · waiting for speech…";
  }

  // ─── Render ──────────────────────────────────────────────────────────────

  if (error) {
    return (
      <div className="voice-interface voice-interface--error">
        <p className="error-msg">{error}</p>
        <button className="btn btn-secondary" onClick={onEnd}>
          Go Back
        </button>
      </div>
    );
  }

  const isConnecting = meetingState !== "joined-meeting";
  return (
    <div className="voice-interface">
      {/* Invisible audio elements for each remote participant (the bot) */}
      {remoteIds.map((id) => (
        <RemoteAudio key={id} participantId={id} />
      ))}

      {isConnecting ? (
        <div className="connecting-indicator">
          <div className="spinner" />
          <p>Connecting to your assistant…</p>
        </div>
      ) : (
        <>
          {/* Agent status */}
          <div className="agent-status">
            <AudioLevelRing active={agentSpeaking} />
            <p className="agent-status__label">
              {agentSpeaking ? "Assistant is speaking…" : "Listening…"}
            </p>
          </div>

          {/* Mic section */}
          {micPermission === "denied" ? (
            <div className="mic-denied">
              🚫 Microphone access is blocked. Open your browser's site settings
              and allow microphone access, then reload the page.
            </div>
          ) : (
            <>
              <MicBar audioLevel={audioLevel} muted={muted} />
              <p className="mic-status-label">{getMicStatusLabel()}</p>
            </>
          )}

          {/* Controls */}
          <div className="controls">
            <button
              className={`btn btn-mic ${muted ? "btn-mic--muted" : ""}`}
              onClick={toggleMute}
              title={muted ? "Unmute microphone" : "Mute microphone"}
              disabled={micPermission === "denied"}
            >
              {muted ? "🎤 Unmute" : "🎤 Mute"}
            </button>

            <button className="btn btn-danger" onClick={handleEnd}>
              End Session
            </button>
          </div>
        </>
      )}
    </div>
  );
}
