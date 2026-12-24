import { type Fact, exactPkr, formatPkr, missingReason } from "@/lib/snapshot";
import { Missing } from "./Missing";
import { SourceLink } from "./SourceLink";
import styles from "./DataTable.module.css";

/** One figure: its value (only when validated) or why it has none, then where it is printed. */
export function FactCell({ fact }: { fact: Fact | undefined }) {
  return (
    <>
      {fact?.value_pkr ? (
        <span className={styles.value} title={exactPkr(fact.value_pkr)}>
          {formatPkr(fact.value_pkr)}
        </span>
      ) : (
        <Missing reason={missingReason(fact)} />
      )}
      {fact?.restated && (
        <span className={styles.note}>restated next year: {formatPkr(fact.restated.value_pkr)}</span>
      )}
      {fact?.restatement_pending && <span className={styles.note}>next year&rsquo;s figure differs; pending review</span>}
      {fact && fact.citations.length > 0 && (
        <span className={styles.cites}>
          {fact.citations.map((c) => (
            <SourceLink key={`${c.doc}-${c.page}-${c.component}-${c.printed}`} citation={c} />
          ))}
        </span>
      )}
    </>
  );
}
