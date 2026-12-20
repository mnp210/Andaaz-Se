import type { SVGProps } from "react";

/**
 * The Andaaz Se mark: a lidded handi (clay cooking pot) with a saffron band.
 * The pot is where family recipes are kept warm; the band is the andaaz.
 */
export function BrandMark({ size = 32, ...rest }: SVGProps<SVGSVGElement> & { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      <circle cx="16" cy="16" r="15.25" fill="var(--c-maroon)" />
      <circle cx="16" cy="7.6" r="1.35" fill="var(--c-paper)" />
      <path d="M10.2 12.1c1.4-2.4 3.4-3.6 5.8-3.6s4.4 1.2 5.8 3.6z" fill="var(--c-paper)" />
      <rect x="8.6" y="12.1" width="14.8" height="2" rx="1" fill="var(--c-paper)" />
      <path
        d="M9.8 14.1c-2.3 2.6-2.4 7.6.8 10.3 1.4 1.1 3.2 1.6 5.4 1.6s4-.5 5.4-1.6c3.2-2.7 3.1-7.7.8-10.3z"
        fill="var(--c-paper)"
      />
      <path
        d="M8.9 18.4c4.6 1.5 9.6 1.5 14.2 0"
        fill="none"
        stroke="var(--c-saffron)"
        strokeWidth="1.7"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function Wordmark({ className = "" }: { className?: string }) {
  return (
    <span
      className={`whitespace-nowrap font-display text-[1.45rem] leading-none tracking-[-0.02em] ${className}`}
    >
      Andaaz <em className="text-maroon">Se</em>
    </span>
  );
}
