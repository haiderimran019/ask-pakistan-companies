import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";
import { NavLinks } from "./NavLinks";
import styles from "./layout.module.css";

export const metadata: Metadata = {
  title: { default: "Ask Pakistan's Companies", template: "%s · Ask Pakistan's Companies" },
  description:
    "Revenue, profit, debt, assets and cash of PSX-listed cement companies, read from their annual reports, with every figure linked to its source page.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <a className={styles.skip} href="#main">
          Skip to content
        </a>
        <header className={styles.header}>
          <div className={styles.bar}>
            <Link href="/" className={styles.brand}>
              Ask Pakistan&rsquo;s Companies
            </Link>
            <nav aria-label="Primary">
              <NavLinks />
            </nav>
          </div>
        </header>
        <main id="main" className={styles.main} tabIndex={-1}>
          {children}
        </main>
        <footer className={styles.footer}>
          <p className="muted">
            Figures come only from validated lines in each company&rsquo;s own unconsolidated
            annual-report statements, and every one links to the page it was printed on. Not
            investment advice.
          </p>
        </footer>
      </body>
    </html>
  );
}
