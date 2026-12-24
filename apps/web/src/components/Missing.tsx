import styles from "./DataTable.module.css";

/** A missing value: a dash for sighted readers, always followed by its reason. */
export function Missing({ reason }: { reason: string }) {
  return (
    <span className={styles.missing}>
      <span aria-hidden="true">— </span>
      {reason}
    </span>
  );
}
