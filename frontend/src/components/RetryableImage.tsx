import { useState, type CSSProperties, type SyntheticEvent } from "react";

const MAX_ATTEMPTS = 4;

/**
 * <img> that retries failed loads with backoff. Page-render endpoints are
 * sandboxed and can sporadically fail under burst load; a plain <img> stays
 * broken until remounted. Retries reuse the same URL — the server-side
 * content-addressed cache makes repeats cheap once one succeeds.
 */
export function RetryableImage({
  src,
  alt,
  className,
  loading = "lazy",
  style,
  onLoad,
}: {
  src: string;
  alt: string;
  className?: string;
  loading?: "lazy" | "eager";
  style?: CSSProperties;
  onLoad?: (event: SyntheticEvent<HTMLImageElement>) => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);

  if (failed) {
    return (
      <span
        role="img"
        aria-label={alt}
        className={`flex items-center justify-center bg-slate-100 text-xs text-slate-600 ${className ?? ""}`}
      >
        unavailable
      </span>
    );
  }

  const retrySrc =
    attempt === 0 ? src : `${src}${src.includes("?") ? "&" : "?"}_retry=${attempt}`;

  return (
    <img
      src={retrySrc}
      alt={alt}
      loading={loading}
      decoding="async"
      className={className}
      style={style}
      onLoad={onLoad}
      onError={() => {
        if (attempt + 1 >= MAX_ATTEMPTS) {
          setFailed(true);
          return;
        }
        const next = attempt + 1;
        window.setTimeout(() => setAttempt(next), 1000 * next);
      }}
    />
  );
}
