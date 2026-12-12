"use client";

import { Mic, MicOff, Square, Volume2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { toast } from "@/components/ui/toaster";

type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start: () => void;
  stop: () => void;
  onresult: ((event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
};

function recognitionClass(): (new () => Recognition) | null {
  if (typeof window === "undefined") return null;
  const scope = window as unknown as { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

/** Dictate a question (browser speech recognition). Hidden where the browser can't do it. */
export function VoiceInputButton({ onText, disabled }: { onText: (text: string, final: boolean) => void; disabled?: boolean }) {
  const [supported, setSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const recognition = useRef<Recognition | null>(null);

  useEffect(() => setSupported(recognitionClass() !== null), []);
  useEffect(() => () => recognition.current?.stop(), []);

  if (!supported) return null;

  const toggle = () => {
    if (listening) {
      recognition.current?.stop();
      return;
    }
    const Speech = recognitionClass();
    if (!Speech) return;
    const instance = new Speech();
    instance.lang = navigator.language || "en-US";
    instance.continuous = false;
    instance.interimResults = true;
    instance.onresult = (event) => {
      let text = "";
      let final = false;
      for (let index = 0; index < event.results.length; index += 1) {
        text += event.results[index][0].transcript;
        final = event.results[index].isFinal;
      }
      onText(text.trim(), final);
    };
    instance.onerror = (event) => {
      if (event.error === "not-allowed") toast.error("Microphone access is blocked", { description: "Allow the microphone for this site to dictate questions." });
      else if (event.error !== "aborted" && event.error !== "no-speech") toast.error("Voice input stopped", { description: event.error });
    };
    instance.onend = () => setListening(false);
    recognition.current = instance;
    instance.start();
    setListening(true);
  };

  return (
    <button
      type="button"
      onClick={toggle}
      disabled={disabled}
      className={cn("ghost-icon-button h-8 w-8 disabled:opacity-40", listening && "!text-red-500")}
      aria-label={listening ? "Stop voice input" : "Voice input"}
      aria-pressed={listening}
      title={listening ? "Stop dictation" : "Dictate (voice input)"}
    >
      {listening ? <span className="relative flex"><MicOff className="h-4 w-4" /><span className="absolute -right-0.5 -top-0.5 h-2 w-2 animate-ping rounded-full bg-red-500" /></span> : <Mic className="h-4 w-4" />}
    </button>
  );
}

/** Answer text without Markdown, citation markers and code, for speaking. */
export function speakableText(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[*_`#>|]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Read an answer aloud (browser speech synthesis). */
export function ReadAloudButton({ text }: { text: string }) {
  const [supported, setSupported] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  useEffect(() => setSupported(typeof window !== "undefined" && "speechSynthesis" in window), []);
  useEffect(() => () => { if (speaking) window.speechSynthesis.cancel(); }, [speaking]);
  if (!supported || !text.trim()) return null;

  const toggle = () => {
    const synth = window.speechSynthesis;
    if (speaking) {
      synth.cancel();
      setSpeaking(false);
      return;
    }
    synth.cancel();
    const utterance = new SpeechSynthesisUtterance(speakableText(text));
    utterance.lang = document.documentElement.lang || navigator.language || "en-US";
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    synth.speak(utterance);
    setSpeaking(true);
  };

  return (
    <button onClick={toggle} className={cn("ghost-icon-button", speaking && "!text-brand-500")} aria-label={speaking ? "Stop reading aloud" : "Read answer aloud"} aria-pressed={speaking} title={speaking ? "Stop" : "Read aloud"}>
      {speaking ? <Square className="h-3.5 w-3.5 fill-current" /> : <Volume2 className="h-4 w-4" />}
    </button>
  );
}
