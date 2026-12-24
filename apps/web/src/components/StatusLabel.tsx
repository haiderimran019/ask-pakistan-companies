import styles from "./StatusLabel.module.css";

export type Tone = "good" | "warning" | "neutral" | "critical";

/** A status in words; the colour only repeats it. */
export function StatusLabel({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return <span className={`${styles.label} ${styles[tone]}`}>{children}</span>;
}
