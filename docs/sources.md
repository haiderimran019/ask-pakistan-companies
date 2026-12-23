# Sources

**Primary source:** the PSX Data Portal company page `https://dps.psx.com.pk/company/<TICKER>`. Annual reports are filed there as "Transmission of Annual Report for the year ended …", with PDFs at `https://dps.psx.com.pk/download/document/<id>.pdf`.

**Fallback:** the company's own investor-relations page.

Checked 2026-12-23:
- `dps.psx.com.pk` serves no robots.txt (404). `www.psx.com.pk/robots.txt` disallows only `/cgi-bin/`.
- Downloads run at most once every 3 seconds with an identifying User-Agent. If a download is blocked, the pipeline stops and a human is asked for the file.

| Ticker | Company | Company site (fallback) | FY2026 annual report seen on PSX page |
|---|---|---|---|
| LUCK | Lucky Cement | lucky-cement.com | yes (doc 282262) |
| BWCL | Bestway Cement | bestway.com.pk | to locate in M1 |
| DGKC | D.G. Khan Cement | dgcement.com | to locate in M1 |
| MLCF | Maple Leaf Cement | kmlg.com | yes (doc 281787) |
| FCCL | Fauji Cement | fccl.com.pk (returns 403 to automated requests) | yes (doc 282314) |
| CHCC | Cherat Cement | gfg.com.pk | to locate in M1 |
| KOHC | Kohat Cement | kohatcement.com | to locate in M1 |
| PIOC | Pioneer Cement | pioneercement.com | yes (doc 281695) |
| ACPL | Attock Cement Pakistan | attockcement.com redirects to falconcement.com.pk (to verify) | yes (doc 282102) |
| POWER | Power Cement | powercement.com.pk | yes (doc 283792) |

Backups: GWLC (Gharibwal), FLYNG (Flying), THCCL (Thatta).

The exact URL, SHA-256 and download date of every file will be recorded in `data/manifest.csv` (Milestone 1). The URL list is reviewed before any bulk download.
