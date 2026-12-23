import type { Status } from "@/lib/api";
import styles from "./StatusLabel.module.css";

const TEXT: Record<Status, string> = {
  answered: "Answered",
  partial: "Partly answered",
  refused: "Not answered",
  error: "Error",
};

/** The answer's status, in words (colour only repeats it). */
export function StatusLabel({ status }: { status: Status }) {
  return <span className={`${styles.label} ${styles[status]}`}>{TEXT[status]}</span>;
}
