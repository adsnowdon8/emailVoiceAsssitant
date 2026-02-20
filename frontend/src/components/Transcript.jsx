/**
 * Transcript
 *
 * Displays a scrollable log of the conversation.
 * Entries are added by App.jsx via the onTranscript callback which is wired
 * to Daily app-messages sent from the Pipecat bot.
 *
 * Even without app-message integration the component still renders a helpful
 * "conversation will appear here" placeholder, so it degrades gracefully.
 */

import React, { useEffect, useRef } from "react";
import Markdown from "react-markdown";

export default function Transcript({ entries }) {
  const bottomRef = useRef(null);

  // Auto-scroll to latest entry
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [entries]);

  return (
    <div className="transcript">
      <h2 className="transcript__heading">Conversation</h2>

      <div className="transcript__scroll">
        {entries.length === 0 ? (
          <p className="transcript__empty">
            The conversation will appear here once you start speaking.
          </p>
        ) : (
          entries.map((entry, idx) => (
            <div
              key={idx}
              className={`transcript__entry transcript__entry--${entry.role}`}
            >
              <span className="transcript__role">
                {entry.role === "assistant" ? "🤖 Assistant" : "🧑 You"}
              </span>
              <div className="transcript__text">
                <Markdown>{entry.text}</Markdown>
              </div>
              <span className="transcript__time">{entry.ts}</span>
            </div>
          ))
        )}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
