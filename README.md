# James Delaney Caravans LTD — Showroom & DoneDeal Auto-Sync

## Included Files
- `index.html` — Public dealership website (UK flagship dealership layout, live stock filters, finance calculator, enquiry & part-exchange forms)
- `admin.html` — Dealer login panel to edit prices/status, add manual stock, publish to GitHub, and manage customer enquiries
- `stock.json` — Live inventory feed loaded automatically by `index.html` and `admin.html`
- `sync_donedeal.py` — Playwright scraper that pulls active listings and high-res photos from `https://www.donedeal.ie/dealer/james-delaney-caravans-ltd`
- `.github/workflows/sync-donedeal.yml` — GitHub Actions workflow that runs `sync_donedeal.py` every 30 minutes automatically

## Quick GitHub Setup
1. Unzip this archive and upload all files (including the `.github` folder) to a new GitHub repository.
2. Go to **Settings → Pages → Build and deployment → Source: `Deploy from a branch` (`main` / `/root`)**.
3. Go to **Actions → Auto-Sync DoneDeal Stock → Run workflow** to pull your live DoneDeal ads immediately.
4. For the Dealer Login (`admin.html`) and Enquiries database, create a free Firebase project (Email/Password Auth + Firestore) and paste your `firebaseConfig` into `index.html` and `admin.html`.
