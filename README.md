# Credit Card Statement PDF Parser

Parses credit card statement PDFs and extracts key data fields via a Streamlit web app.

Supported issuers:
- American Express
- Chase
- Citi
- Capital One
- Bank of America

Extracted fields:
- issuer_name
- card_last4
- billing_cycle_start, billing_cycle_end
- payment_due_date
- statement_balance

## Prerequisites
- Python 3.9+
- Windows PowerShell (commands below are PowerShell-friendly)

## Setup
1) Open PowerShell and navigate to the project folder:
```powershell
cd "D:\\Deep Learning\\PDF_Parser"
```
2) (Optional) Create and activate a virtual environment:
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
3) Install dependencies:
```powershell
pip install -r requirements.txt
```

## Launch the Streamlit App
```powershell
streamlit run streamlit_app.py
```
Then open the local URL printed in the console (usually `http://localhost:8501`).

## Using the App
1) Select an issuer (optional) or leave as Auto-detect.
2) Enter the PDF password if your file is protected (optional).
3) Upload your statement PDF.
4) In "Statement Summary" tab, click "Extract Summary" to view and download `summary.json`.
5) In "Transaction Details" tab, click "Extract Transactions" to preview a table and download `transactions.csv`.

## Outputs
- Summary JSON: Downloadable from the "Statement Summary" tab.
- Transactions CSV: Downloadable from the "Transaction Details" tab with smart column ordering.

## Tips
- Quote file paths that contain spaces when needed.
- If the default port is busy, run with a custom port:
```powershell
streamlit run streamlit_app.py --server.port 8502
```
