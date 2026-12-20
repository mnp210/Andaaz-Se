"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { validateVideoFiles } from "./validate-video-file";

export type SelectedVideo = {
  file: File;
  /** Local object URL for previewing. Owned and revoked by this hook. */
  previewUrl: string;
};

/**
 * Holds the one recording the user has chosen, plus any validation message.
 *
 * Object URLs are created when a file is accepted and revoked when the file
 * is replaced, removed, or the component using this hook unmounts.
 * An invalid choice never discards a valid file that was already selected.
 */
export function useVideoSelection() {
  const [selected, setSelected] = useState<SelectedVideo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const urlRef = useRef<string | null>(null);

  const revokeCurrent = () => {
    if (urlRef.current) {
      URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
    }
  };

  const select = useCallback((files: FileList | File[] | null): boolean => {
    const result = validateVideoFiles(files);
    if (!result.ok) {
      setError(result.message);
      return false;
    }

    const previewUrl = URL.createObjectURL(result.file);
    revokeCurrent();
    urlRef.current = previewUrl;
    setSelected({ file: result.file, previewUrl });
    setError(null);
    return true;
  }, []);

  const clear = useCallback(() => {
    revokeCurrent();
    setSelected(null);
    setError(null);
  }, []);

  const dismissError = useCallback(() => setError(null), []);

  useEffect(() => revokeCurrent, []);

  return { selected, error, select, clear, dismissError };
}
