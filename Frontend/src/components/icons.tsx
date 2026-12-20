import type { SVGProps } from "react";

/**
 * Small line icons drawn for Andaaz Se. All use currentColor and are hidden
 * from assistive technology; the control or text beside them carries meaning.
 */
type IconProps = SVGProps<SVGSVGElement> & { size?: number };

function Svg({ size = 20, children, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {children}
    </svg>
  );
}

export function IconArrowRight(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M5 12h14" />
      <path d="m13 6 6 6-6 6" />
    </Svg>
  );
}

export function IconArrowUp(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 19V5" />
      <path d="m6 11 6-6 6 6" />
    </Svg>
  );
}

export function IconPlay(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M8.25 5.6v12.8L18.6 12z" />
    </Svg>
  );
}

export function IconVideo(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="2.75" y="6" width="13.5" height="12" rx="2.5" />
      <path d="m16.25 10.25 4.25-2.5v8.5l-4.25-2.5" />
    </Svg>
  );
}

export function IconReplace(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M4 9a8 8 0 0 1 14.4-3.2L20 7.5" />
      <path d="M20 3.5v4h-4" />
      <path d="M20 15a8 8 0 0 1-14.4 3.2L4 16.5" />
      <path d="M4 20.5v-4h4" />
    </Svg>
  );
}

export function IconClose(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M6 6l12 12" />
      <path d="M18 6 6 18" />
    </Svg>
  );
}

export function IconCheck(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m5 12.5 4.5 4.5L19 7.5" />
    </Svg>
  );
}

export function IconAlert(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7.5v5.25" />
      <path d="M12 16.25h.01" />
    </Svg>
  );
}

/** A phone held up to record. */
export function IconRecord(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="6.5" y="2.75" width="11" height="18.5" rx="2.5" />
      <circle cx="12" cy="11" r="2.75" />
      <path d="M10.5 18h3" />
    </Svg>
  );
}

/** Speech and a hand: the cook's words and actions. */
export function IconWordsHands(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M3.5 5.5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2H9l-3 2.5v-2.5h-.5a2 2 0 0 1-2-2z" />
      <path d="M11.5 20.5c-1.6-.9-3-2.4-3.4-3.6-.3-.8.5-1.4 1.2-.9l1.2.9v-4.4a1 1 0 0 1 2 0v2.5" />
      <path d="M12.5 15v-1a1 1 0 0 1 2 0v1.2m0-.2a1 1 0 0 1 2 0v.7m0-.2a1 1 0 0 1 2 0v2.2c0 1.6-.8 2.9-2 3.8" />
    </Svg>
  );
}

/** An open recipe book. */
export function IconBook(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 6.5c-1.8-1.4-4.6-2-7.75-1.75v13c3.15-.25 5.95.35 7.75 1.75" />
      <path d="M12 6.5c1.8-1.4 4.6-2 7.75-1.75v13c-3.15-.25-5.95.35-7.75 1.75" />
      <path d="M12 6.5v13" />
    </Svg>
  );
}
