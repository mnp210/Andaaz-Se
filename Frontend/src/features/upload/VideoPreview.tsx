"use client";

import { useId, useState } from "react";
import { IconVideo } from "@/components/icons";

type VideoPreviewProps = {
  src: string;
  fileName: string;
  onDuration?: (seconds: number) => void;
};

/**
 * Local preview of the chosen recording. Render with `key={src}` so each new
 * file gets a fresh element and a fresh "could this browser play it?" state.
 */
export function VideoPreview({ src, fileName, onDuration }: VideoPreviewProps) {
  const [failed, setFailed] = useState(false);
  const descriptionId = useId();

  return (
    <div className="relative overflow-hidden rounded-md bg-ink">
      {failed ? (
        <div className="flex aspect-video flex-col items-center justify-center gap-3 px-6 text-center text-paper/85">
          <IconVideo size={28} className="text-saffron" />
          <p className="max-w-[36ch] text-[0.95rem] leading-relaxed">
            Your browser can’t preview this video format, but the file is selected and ready.
          </p>
        </div>
      ) : (
        <video
          src={src}
          controls
          playsInline
          preload="metadata"
          aria-label={`Preview of ${fileName}`}
          aria-describedby={descriptionId}
          className="block aspect-video w-full bg-ink object-contain"
          onLoadedMetadata={(event) => onDuration?.(event.currentTarget.duration)}
          onError={() => setFailed(true)}
        />
      )}
      <p id={descriptionId} className="sr-only">
        A preview of the recording you selected, playing from your device. It has not been uploaded.
      </p>
    </div>
  );
}
