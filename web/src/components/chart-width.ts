import { useCallback, useEffect, useState } from "react";

/** The width of a chart's box, in pixels, as it changes. */
export function useWidth(): [(node: HTMLElement | null) => void, number] {
  const [width, setWidth] = useState(0);
  const [watching, setWatching] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!watching) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.floor(entry.contentRect.width));
    });
    observer.observe(watching);
    return () => observer.disconnect();
  }, [watching]);
  return [useCallback((node: HTMLElement | null) => setWatching(node), []), width];
}
