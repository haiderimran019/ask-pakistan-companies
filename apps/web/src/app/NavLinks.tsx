"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import styles from "./layout.module.css";

const LINKS = [
  { href: "/", label: "Ask" },
  { href: "/health", label: "Health" },
];

/** The primary navigation links; the current page is marked for sight and for assistive technology. */
export function NavLinks() {
  const path = usePathname();
  return (
    <ul className={styles.nav}>
      {LINKS.map((l) => (
        <li key={l.href}>
          <Link href={l.href} aria-current={path === l.href ? "page" : undefined}>
            {l.label}
          </Link>
        </li>
      ))}
    </ul>
  );
}
