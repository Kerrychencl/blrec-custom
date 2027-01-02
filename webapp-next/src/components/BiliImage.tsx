import { useState } from 'react';
import { Radio, User } from 'lucide-react';

interface BiliImageProps {
  src?: string | null;
  alt: string;
  kind: 'cover' | 'avatar';
  className?: string;
}

export function BiliImage({ src, alt, kind, className = '' }: BiliImageProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const failed = Boolean(src && failedSrc === src);

  if (!src || failed) {
    return (
      <div
        aria-label={alt}
        className={`flex items-center justify-center ${className}`}
        style={{
          background: 'var(--bg-subtle)',
          color: 'var(--text-muted)',
        }}
      >
        {kind === 'avatar' ? (
          <User aria-hidden="true" className="h-1/2 w-1/2" />
        ) : (
          <Radio aria-hidden="true" className="h-6 w-6 opacity-60" />
        )}
      </div>
    );
  }

  return (
    <img
      src={src}
      alt={alt}
      referrerPolicy="no-referrer"
      loading="lazy"
      decoding="async"
      onError={() => setFailedSrc(src ?? null)}
      className={className}
    />
  );
}
