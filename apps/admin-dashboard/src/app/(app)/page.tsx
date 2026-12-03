import { Overview } from "./overview";

export default function Page() {
  // The panel appears only when an assistant is deployed beside a live core.
  return <Overview assistant={!!process.env.ASSISTANT_URL && !!process.env.CORE_BASE_URL} />;
}
