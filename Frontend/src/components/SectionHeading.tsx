import type { ReactNode } from "react";

type SectionHeadingProps = {
  id: string;
  eyebrow: string;
  title: ReactNode;
  description?: ReactNode;
  className?: string;
};

/** Eyebrow, h2 and an optional lead paragraph, used to open every section. */
export function SectionHeading({ id, eyebrow, title, description, className = "" }: SectionHeadingProps) {
  return (
    <div className={className}>
      <p className="eyebrow flex items-center gap-3">
        <span aria-hidden="true" className="h-px w-8 bg-saffron" />
        {eyebrow}
      </p>
      <h2 id={id} className="mt-5 text-[length:var(--t-h2)] leading-[1.06] text-ink">
        {title}
      </h2>
      {description ? (
        <p className="mt-5 max-w-[46ch] text-[length:var(--t-lead)] leading-relaxed text-ink-soft">
          {description}
        </p>
      ) : null}
    </div>
  );
}
