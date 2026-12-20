import { BrandMark, Wordmark } from "@/components/BrandMark";
import { IconArrowRight, IconReplace } from "@/components/icons";

type HeaderProps = {
  /** Provided when viewing a prepared recipe so header actions return cleanly to upload. */
  onReturnToUpload?: () => void;
};

export function Header({ onReturnToUpload }: HeaderProps) {
  return (
    <header className="sticky top-0 z-40 border-b border-line/80 bg-cream/90 backdrop-blur-md supports-[backdrop-filter]:bg-cream/80">
      <div className="wrap flex h-[4.25rem] items-center justify-between gap-4 sm:h-[4.75rem]">
        {onReturnToUpload ? (
          <button
            type="button"
            onClick={onReturnToUpload}
            className="group -m-2 flex min-h-11 cursor-pointer items-center gap-2.5 p-2 text-left"
            aria-label="Andaaz Se, return to upload"
          >
            <BrandMark
              size={34}
              className="transition-transform duration-300 ease-out group-hover:-translate-y-0.5"
            />
            <Wordmark />
          </button>
        ) : (
          /* "#top" with no matching id scrolls to the very top of the document. */
          <a
            href="#top"
            className="group -m-2 flex min-h-11 items-center gap-2.5 p-2"
            aria-label="Andaaz Se, back to top"
          >
            <BrandMark
              size={34}
              className="transition-transform duration-300 ease-out group-hover:-translate-y-0.5"
            />
            <Wordmark />
          </a>
        )}

        <nav aria-label="Primary" className="flex items-center gap-2 sm:gap-6">
          {onReturnToUpload ? (
            <button type="button" onClick={onReturnToUpload} className="btn btn-quiet px-3.5 sm:px-5">
              <IconReplace size={16} />
              <span className="sm:hidden">New video</span>
              <span className="hidden sm:inline">Preserve another recording</span>
            </button>
          ) : (
            <>
              <a
                href="#how-it-works"
                className="link-draw hidden py-2 text-[0.95rem] font-medium text-ink-soft hover:text-ink sm:inline"
              >
                How it works
              </a>
              <a href="#upload" className="btn btn-solid">
                <span className="sm:hidden">Preserve</span>
                <span className="hidden sm:inline">Preserve a recipe</span>
                <IconArrowRight size={16} className="btn-arrow" />
              </a>
            </>
          )}
        </nav>
      </div>
    </header>
  );
}
