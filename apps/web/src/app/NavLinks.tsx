"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import styles from "./layout.module.css";

const LINKS = [
  { href: "/", label: "Dashboard" },
  { href: "/coverage", label: "Coverage" },
];

/** The dashboard link stays current on every metric and company view. */
function current(path: string, href: string): boolean {
  if (href === "/") return path === "/" || path.startsWith("/metrics/") || path.startsWith("/companies/");
  return path === href;
}

/** The primary navigation links; the current page is marked for sight and for assistive technology. */
export function NavLinks() {
  const path = usePathname();
  return (
    <ul className={styles.nav}>
      {LINKS.map((l) => (
        <li key={l.href}>
          <Link href={l.href} aria-current={current(path, l.href) ? "page" : undefined}>
            {l.label}
          </Link>
        </li>
      ))}
    </ul>
  );
}
