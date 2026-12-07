# Studio RD – Quotation System (Vercel + Neon PostgreSQL)

Creative photography quotations for **Memoraa Photography & Films** and **RD Cinematics & Photography**:
contacts → quotation → designed PDF (WhatsApp / e-mail / download) → master tracker.

| Part | Technology |
|---|---|
| Web app | Python **Flask** (Vercel Python function – `api/index.py`) |
| Database | **Neon PostgreSQL** (tables are created automatically on first use) |
| Logos & photos | Stored inside the database (no disk needed) |
| PDF | Node function `api/pdf.js` using serverless Chromium (`@sparticuz/chromium`) |

```
api/index.py     Vercel entry (Flask)         templates/    HTML pages + designed quote
api/pdf.js       PDF maker (Node + Chromium)  public/static CSS, JS, fonts, emoji
app.py           the whole backend            vercel.json   routing
```

---------------------------------------------------------------------------------------------------

## STEP-BY-STEP DEPLOYMENT

### Step 1 – Create the Neon database (2 min)
1. Go to **https://neon.tech** → sign up (free) → **Create project** (name: `studio-rd`, region: closest to you, e.g. *Singapore* / *Mumbai* if shown).
2. On the project dashboard click **Connect**. Turn **ON "Connection pooling"**.
3. Copy the connection string – it looks like  
   `postgresql://neondb_owner:xxxx@ep-xxxx-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`  
   Keep it safe – this is your `DATABASE_URL`. (No tables to create – the app does it.)

### Step 2 – Put the project on GitHub (3 min)
1. Create a **new empty repository** on https://github.com/new (name `studio-rd`, **Private**, do NOT add README).
2. In the project folder run:
   ```bash
   git init            # skip if the .git folder already exists
   git add .
   git commit -m "Studio RD quotation system"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/studio-rd.git
   git push -u origin main
   ```
   `.env` is already in `.gitignore`, so your secrets are never uploaded.

### Step 3 – Deploy on Vercel (5 min)
1. Go to **https://vercel.com** → sign up with GitHub → **Add New… → Project** → **Import** your `studio-rd` repository.
2. **Framework Preset: `Other`**. Leave Build Command / Output Directory / Install Command **empty**.
3. Open **Environment Variables** and add:

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | the Neon string from Step 1 |
   | `SECRET_KEY` | long random text (`python -c "import secrets; print(secrets.token_hex(32))"`) |
   | `ADMIN_MOBILE` | `7397918997` (admin login ID) |
   | `ADMIN_PASSWORD` | the admin password (kept only here – never in GitHub) |
   | *(optional)* `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` | for sending e-mail with the PDF |
   | *(optional)* `BASE_URL` | only if you use your own domain |

4. Click **Deploy**. After ~2 minutes you get a link like `https://studio-rd.vercel.app`.

### Step 4 – First use
**Admin:** open the link → **Log in** with `ADMIN_MOBILE` + `ADMIN_PASSWORD` (the account is created automatically).
Change the password in **Settings → Account** after first login (changing it there is kept; the env value is only used once).

**New users:** **Sign up** → request goes to the admin → admin opens the **Admin** tab → **Approve** → the user can now log in.
Admin can also Reject, Disable (logs them out instantly) or Delete an account.
Existing accounts from before this update are automatically treated as approved.

For the admin / first use:
2. **Settings** → add your second company, upload both logos, portfolio links, phone / e-mail.
3. **Contacts** → add a customer → **Quotation** → create the quote → **Save** → download / share the PDF.

### Step 5 – Updating later
Change code → `git add . && git commit -m "change" && git push` → Vercel redeploys automatically.

### Optional – your own domain
Vercel → Project → **Settings → Domains** → add e.g. `quotes.memoraa.in` and follow the DNS instructions.
Then add `BASE_URL=https://quotes.memoraa.in` in Environment Variables and **Redeploy**.

---------------------------------------------------------------------------------------------------

## PDF formats & downloading
* When creating a quote, **step 1 – PDF format**: choose **Landscape** (16:9 slides) or **Portrait** (A4 pages), each in 3 colour themes
  (*Royal Gold*, *Emerald Luxe*, *Rose Blush*) = 6 formats. You can change the format later on the quote page (drop-down) – the PDF is rebuilt in the new format.
* **Download PDF** builds the file and **saves it to the device** (named like `QT-2026-0001 - Customer Name.pdf`); it never opens the PDF in the browser tab.
* The PDF is sent in streamed chunks, so Vercel's 4.5 MB response limit no longer blocks quotes with many photos.
* Existing quotes keep working – they default to *Landscape · Royal Gold* (same look as before).

## Things to know
* **Free plan limits:** Vercel Hobby is for personal / non-commercial use – for a business, Vercel Pro is the
  allowed plan. Neon free gives 0.5 GB (thousands of quotes; each photo uses ~100–300 KB).
* **Photos:** shrunk in the browser to 1800 px before upload (Vercel allows ~4.5 MB per request). Use 4–10 best landscape photos per quote.
* **PDF:** the first PDF after a quiet period takes ~5–10 s (Chromium starts); later ones are faster.
  Large PDFs are streamed, so many photos are fine; very large files simply take longer.
* **WhatsApp:** on a phone the PDF is shared directly; on a computer the PDF downloads and WhatsApp opens with the
  message ready – attach the file. (Automatic sending needs the paid WhatsApp Business API.)
* **Vercel "Deployment Protection":** if you turn on password protection for the project, the PDF maker cannot open
  the quote page. Keep protection off for **Production** (default).
* **Backups:** Neon keeps history (restore window on the free plan is short). Use Neon → *Branches / Backups* or
  `pg_dump "$DATABASE_URL" > backup.sql` regularly.

## Troubleshooting
| Problem | Fix |
|---|---|
| "DATABASE_URL is not set" | Add the variable in Vercel → Settings → Environment Variables → **Redeploy** |
| "SECRET_KEY environment variable is not set" | Add `SECRET_KEY`, redeploy |
| Connection / SSL error | Use the Neon string that ends with `?sslmode=require` |
| "PDF could not be created … 401" | Deployment Protection is on – open the **Production** domain, or turn protection off |
| PDF timeout | Try again (cold start); reduce photos |
| **404 "This page could not be found" on every page** | 1) Make sure you deployed the latest code (`git push`, then check the new deployment is *Ready*). 2) Open `https://YOUR-SITE.vercel.app/healthz` – it must show `{"ok":true,...}`. 3) In Vercel → Settings → General: **Root Directory** must be the folder that contains `app.py` and `vercel.json` (if your GitHub repo has an extra parent folder, set it here), and **Framework Preset = Other**. |
| 500 on first page | Vercel → project → **Logs** shows the exact error |

---------------------------------------------------------------------------------------------------

## Run on your own computer (optional)
```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt && playwright install chromium
cp .env.example .env      # fill DATABASE_URL (a Neon *dev branch* is ideal) and SECRET_KEY
python app.py             # http://127.0.0.1:5000
```
Locally the PDF is made with Playwright; on Vercel with `api/pdf.js`.
