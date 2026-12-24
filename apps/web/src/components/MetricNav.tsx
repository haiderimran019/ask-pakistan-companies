import Link from "next/link";
import { METRICS, type MetricCode } from "@/lib/snapshot";
import styles from "./MetricNav.module.css";

/** Links to each metric's view; the current one is marked for sight and for assistive technology. */
export function MetricNav({ current }: { current: MetricCode }) {
  return (
    <nav aria-label="Metric" className={styles.nav}>
      <ul className={styles.list}>
        {METRICS.map((m) => (
          <li key={m.code}>
            <Link
              href={m.code === "revenue" ? "/" : `/metrics/${m.code}`}
              className={styles.link}
              aria-current={m.code === current ? "page" : undefined}
            >
              {m.name}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
