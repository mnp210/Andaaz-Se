import { BrandMark, Wordmark } from "@/components/BrandMark";
import { IconArrowUp } from "@/components/icons";
import { BRAND_PROMISE } from "@/lib/brand";

export function Footer() {
  return (
    <footer className="border-t border-line bg-paper">
      <div className="wrap grid gap-10 py-14 md:grid-cols-12 md:items-end md:py-16">
        <div className="md:col-span-7">
          <div className="flex items-center gap-2.5">
            <BrandMark size={30} />
            <Wordmark />
          </div>
          <p className="mt-6 max-w-[28ch] font-display text-[1.6rem] leading-[1.2] text-ink sm:text-[1.85rem]">
            {BRAND_PROMISE}
          </p>
        </div>

        <div className="flex flex-col gap-6 md:col-span-5 md:items-end md:text-right">
          <p className="max-w-[34ch] text-muted">
            Made to preserve the recipes we grew up with.
          </p>
          <a
            href="#top"
            className="inline-flex min-h-11 items-center gap-2 self-start text-[0.95rem] font-medium text-ink-soft hover:text-maroon md:self-end"
          >
            <span className="link-draw">Back to top</span>
            <IconArrowUp size={16} />
          </a>
        </div>
      </div>
    </footer>
  );
}
