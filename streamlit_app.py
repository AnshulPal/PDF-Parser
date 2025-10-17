import json
import csv
import re
from io import BytesIO, StringIO
from pathlib import Path
from typing import Optional

import streamlit as st

from parser import SUPPORTED_ISSUERS, parse_pdf, extract_transactions, _write_transactions_csv
import sys
from io import StringIO

st.set_page_config(page_title="Credit Card PDF Parser", layout="centered")

st.title("Credit Card Statement Parser")

st.markdown(
    "Select issuer, provide password if needed, and upload a statement PDF to extract key fields and transactions with smart column detection."
)

col1, col2 = st.columns(2)
with col1:
    issuer = st.selectbox("Issuer (optional)", options=["Auto-detect"] + SUPPORTED_ISSUERS, index=0)
with col2:
    password = st.text_input("PDF password (optional)", type="password")

uploaded = st.file_uploader("Upload statement PDF", type=["pdf"], accept_multiple_files=False)

if uploaded:
    tab1, tab2 = st.tabs(["Statement Summary", "Transaction Details"])
    
    with tab1:
        if st.button("Extract Summary", type="primary"):
            try:
                data = uploaded.read()
                file_like = BytesIO(data)
                issuer_hint: Optional[str] = None if issuer == "Auto-detect" else issuer
                parsed = parse_pdf(file_like, password=password or None, issuer_hint=issuer_hint)
                result = parsed.as_dict()

                st.subheader("Extracted Fields")
                st.json(result)

                with st.expander("Download Summary JSON"):
                    st.download_button(
                        label="Download summary.json",
                        data=json.dumps(result, indent=2).encode("utf-8"),
                        file_name="summary.json",
                        mime="application/json",
                    )
            except Exception as e:
                st.error(f"Failed to parse PDF: {e}")
    
    with tab2:
        if st.button("Extract Transactions", type="primary"):
            try:
                data = uploaded.read()
                file_like = BytesIO(data)
                issuer_hint: Optional[str] = None if issuer == "Auto-detect" else issuer
                
                # Capture click.echo output to prevent errors in Streamlit
                old_stdout = sys.stdout
                sys.stdout = StringIO()
                
                try:
                    transactions = extract_transactions(file_like, password=password or None, issuer_hint=issuer_hint)
                finally:
                    # Restore stdout
                    sys.stdout = old_stdout
                
                if not transactions:
                    st.warning("No transactions found in the PDF.")
                else:
                    st.subheader(f"Found {len(transactions)} Transactions")
                    
                    # Show extraction info
                    st.info("✨ Enhanced extraction: Smart column detection across pages, automatic deduplication, and priority column ordering")
                    
                    # Display transactions in a table
                    if transactions:
                        # Convert to DataFrame for better display
                        import pandas as pd
                        df = pd.DataFrame(transactions)
                        st.dataframe(df, use_container_width=True)
                        
                        # Show summary stats
                        col1, col2, col3, col4 = st.columns(4)
                        with col1:
                            st.metric("Total Transactions", len(transactions))
                        with col2:
                            total_amount = sum(float(t.get("amount", 0)) for t in transactions)
                            st.metric("Total Amount", f"${total_amount:.2f}")
                        with col3:
                            debit_count = sum(1 for t in transactions if t.get("type") == "debit")
                            st.metric("Debit Transactions", debit_count)
                        with col4:
                            unique_columns = len(set().union(*[t.keys() for t in transactions]))
                            st.metric("Columns Detected", unique_columns)
                        
                        # Show extraction source breakdown
                        source_counts = {}
                        for t in transactions:
                            source = t.get("source", "unknown")
                            source_counts[source] = source_counts.get(source, 0) + 1
                        
                        if source_counts:
                            st.caption(f"📊 Extraction sources: {', '.join([f'{k}: {v}' for k, v in source_counts.items()])}")
                    
                    # Download CSV
                    with st.expander("Download Transactions CSV"):
                        if transactions:
                            # Use the improved CSV writing function from parser
                            output = StringIO()
                            
                            # Collect all unique column names across all rows
                            all_columns = set()
                            for row in transactions:
                                all_columns.update(row.keys())
                            
                            # Define priority columns that should appear first (if they exist)
                            priority_columns = [
                                "issuer_name",
                                "card_last4",
                                "date",
                                "transaction_date",
                                "post_date",
                                "description",
                                "amount",
                                "debit",
                                "credit",
                                "type",
                                "category",
                                "reference",
                                "balance",
                                "memo",
                            ]
                            
                            # Build final column order: priority columns first, then alphabetically sorted others
                            fieldnames = []
                            for col in priority_columns:
                                if col in all_columns:
                                    fieldnames.append(col)
                                    all_columns.remove(col)
                            
                            # Add remaining columns alphabetically
                            fieldnames.extend(sorted(all_columns))
                            
                            # Write CSV
                            writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction='ignore')
                            writer.writeheader()
                            
                            # Ensure all rows have all fields (fill missing with empty string)
                            for row in transactions:
                                complete_row = {col: row.get(col, "") for col in fieldnames}
                                writer.writerow(complete_row)
                            
                            st.download_button(
                                label="Download transactions.csv",
                                data=output.getvalue(),
                                file_name="transactions.csv",
                                mime="text/csv",
                            )
                            
                            # Show column info
                            st.caption(f"📊 CSV includes {len(fieldnames)} columns with smart ordering")
                        
            except Exception as e:
                st.error(f"Failed to extract transactions: {e}")

else:
    st.info("Please upload a PDF file to begin extraction.")

st.markdown("---")
st.caption("✨ Enhanced parser with cross-page column detection, intelligent header mapping, automatic deduplication, and priority column ordering. Accuracy may vary per template/revision.")
