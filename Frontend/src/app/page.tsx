import { IconBook, IconRecord, IconWordsHands } from "@/components/icons";
import { SectionHeading } from "@/components/SectionHeading";
import { HomeWorkspace } from "@/features/recipe/HomeWorkspace";

const WORKFLOW_STEPS = [
  {
    number: "01",
    title: "Share a family cooking recording.",
    body: "Film a parent, grandparent, or aunt cooking as they naturally do—no script, no measuring spoons required. Select the video from your phone or computer.",
    Icon: IconRecord,
  },
  {
    number: "02",
    title: "Preserve the cook’s words and visible actions.",
    body: "Every spoken tip and quiet hand gesture—the colour of the tadka, the sound of the pan, the pinch of spice—is kept anchored to the exact moment in the recording.",
    Icon: IconWordsHands,
  },
  {
    number: "03",
    title: "Explore the recipe with beginner-friendly instructions.",
    body: "Follow clear step-by-step guidance alongside the cook’s own words and linked video moments, with honest notes whenever an ingredient is added by andaaz.",
    Icon: IconBook,
  },
] as const;

export default function HomePage() {
  const workflowSection = (
    <section
      id="how-it-works"
      aria-labelledby="how-it-works-heading"
      className="scroll-mt-20 bg-paper py-[var(--s-section)]"
    >
      <div className="wrap grid gap-12 lg:grid-cols-12 lg:gap-16">
        <SectionHeading
          id="how-it-works-heading"
          eyebrow="How Andaaz Se works"
          title={
            <>
              From a kitchen recording to a recipe you can <em className="text-maroon">keep</em>.
            </>
          }
          description="Built to honour how families actually cook—by sight, smell, memory and habit—without turning a lived dish into a sterile formula."
          className="lg:col-span-5"
        />

        <ol className="divide-y divide-line border-y border-line lg:col-span-7">
          {WORKFLOW_STEPS.map(({ number, title, body, Icon }) => (
            <li
              key={number}
              className="grid gap-4 py-8 sm:grid-cols-[4.5rem_1fr] sm:gap-6 sm:py-10"
            >
              <div className="flex items-center justify-between sm:flex-col sm:items-start sm:justify-start sm:gap-3">
                <span
                  aria-hidden="true"
                  className="font-display text-[2rem] italic leading-none text-maroon"
                >
                  {number}
                </span>
                <span className="flex size-10 items-center justify-center rounded-full border border-line bg-cream text-ink-soft">
                  <Icon size={19} />
                </span>
              </div>

              <div>
                <h3 className="text-[length:var(--t-h3)] leading-snug text-ink">{title}</h3>
                <p className="mt-2.5 max-w-[54ch] text-[0.98rem] leading-relaxed text-ink-soft">
                  {body}
                </p>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );

  return <HomeWorkspace workflowSection={workflowSection} />;
}
