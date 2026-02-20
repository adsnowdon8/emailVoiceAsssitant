import React, { useState, useCallback } from "react";
import Daily from "@daily-co/daily-js";
import { DailyProvider } from "@daily-co/daily-react";
import VoiceInterface from "./components/VoiceInterface.jsx";
import Transcript from "./components/Transcript.jsx";

const BACKEND_URL = "/api"; // proxied by Vite dev server

export default function App() {
  const [callObject, setCallObject] = useState(null);
  const [session, setSession] = useState(null); // { session_id, room_url, token }
  const [isStarting, setIsStarting] = useState(false);
  const [error, setError] = useState(null);
  const [transcript, setTranscript] = useState([]);

  const startSession = useCallback(async () => {
    setIsStarting(true);
    setError(null);
    try {
      const resp = await fetch(`${BACKEND_URL}/session/start`, {
        method: "POST",
      });
      if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.detail || `Server error ${resp.status}`);
      }
      const data = await resp.json();

      // Prompt for mic permission before handing off to Daily
      const micStream = await navigator.mediaDevices.getUserMedia({
        audio: true,
      });
      micStream.getTracks().forEach((t) => t.stop());

      const co = Daily.createCallObject();
      co.on("error", (e) => console.error("DEBUG daily error:", e));
      co.on("nonfatal-error", (e) =>
        console.warn("DEBUG daily nonfatal-error:", e),
      );
      co.on("network-connection", (e) =>
        console.log("DEBUG daily network-connection:", e),
      );
      co.on("joined-meeting", (e) =>
        console.log("DEBUG daily joined-meeting:", e),
      );
      co.on("joining-meeting", () =>
        console.log("DEBUG daily joining-meeting"),
      );
      co.on("left-meeting", () => console.log("DEBUG daily left-meeting"));
      co.on("camera-error", (e) =>
        console.error("DEBUG daily camera-error:", e),
      );
      co.on("access-state-updated", (e) =>
        console.log("DEBUG daily access-state-updated:", e),
      );

      // Fire-and-forget per Daily docs — DailyProvider + useMeetingState tracks progress
      co.join({
        url: data.room_url,
        token: data.token,
        audioSource: true,
        videoSource: false,
      });

      setSession(data);
      setCallObject(co);
      setTranscript([]);
    } catch (err) {
      setError(err.message);
    } finally {
      setIsStarting(false);
    }
  }, []);

  const endSession = useCallback(async () => {
    if (!session) return;
    try {
      if (callObject) {
        await callObject.leave().catch(() => {});
        callObject.destroy();
      }
      await fetch(`${BACKEND_URL}/session/${session.session_id}`, {
        method: "DELETE",
      });
    } catch {
      // best-effort
    }
    setCallObject(null);
    setSession(null);
  }, [callObject, session]);

  const addTranscriptEntry = useCallback((role, text) => {
    setTranscript((prev) => [
      ...prev,
      { role, text, ts: new Date().toLocaleTimeString() },
    ]);
  }, []);

  const updateLastAssistantEntry = useCallback((text) => {
    setTranscript((prev) => {
      if (prev.length > 0 && prev[prev.length - 1].role === "assistant") {
        const updated = [...prev];
        updated[updated.length - 1] = { ...updated[updated.length - 1], text };
        return updated;
      }
      return [
        ...prev,
        { role: "assistant", text, ts: new Date().toLocaleTimeString() },
      ];
    });
  }, []);

  return (
    <div className="app">
      <header className="app-header">
        <span className="app-icon">📧</span>
        <h1>Email Voice Assistant</h1>
        {session && <span className="session-badge">Live</span>}
      </header>

      <main className="app-main">
        {!callObject ? (
          <div className="welcome-screen">
            <div className="welcome-card">
              <h2>Your personal email assistant</h2>
              <p>
                Ask questions about your inbox, search for emails, and have
                attachments read aloud — all by voice.
              </p>
              <ul className="example-list">
                <li>"What emails did I receive today?"</li>
                <li>"Read me the latest email from Sarah."</li>
                <li>"What does the PDF attachment say?"</li>
                <li>"Search for emails about the budget proposal."</li>
              </ul>
              {error && <p className="error-msg">{error}</p>}
              <button
                className="btn btn-primary btn-large"
                onClick={startSession}
                disabled={isStarting}
              >
                {isStarting ? "Connecting…" : "Start Voice Session"}
              </button>
            </div>
          </div>
        ) : (
          <DailyProvider callObject={callObject}>
            <div className="session-layout">
              <VoiceInterface
                onEnd={endSession}
                onTranscript={addTranscriptEntry}
                onAssistantStream={updateLastAssistantEntry}
              />
              <Transcript entries={transcript} />
            </div>
          </DailyProvider>
        )}
      </main>
    </div>
  );
}
