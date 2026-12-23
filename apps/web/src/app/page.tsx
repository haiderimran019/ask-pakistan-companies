import { Ask } from "./Ask";
import styles from "./Ask.module.css";

export default function Home() {
  return (
    <>
      <h1>Ask Pakistan&rsquo;s cement companies</h1>
      <p className={styles.scope}>
        10 PSX-listed cement companies · fiscal years 2024 to 2026 · unconsolidated statements ·
        revenue, profit after tax, total debt, total assets and cash. Numbers come only from
        validated report figures; each links to its page.
      </p>
      <Ask />
    </>
  );
}
