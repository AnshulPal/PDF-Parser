import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import click
import dateparser
import pdfplumber
from rapidfuzz import process, fuzz
from io import BytesIO


SUPPORTED_ISSUERS = [
    "American Express",
    "Chase",
    "Citi",
    "Capital One",
    "Bank of America",
]

ISSUER_KEYWORDS = {
    "American Express": ["American Express", "Amex", "americanexpress.com"],
    "Chase": ["Chase", "JPMorgan Chase", "chase.com"],
    "Citi": ["Citi", "Citibank", "citi.com"],
    "Capital One": ["Capital One", "capitalone.com"],
    "Bank of America": ["Bank of America", "BofA", "bankofamerica.com", "Bank of America, N.A."],
}


@dataclass
class ParsedStatement:
    issuer_name: Optional[str]
    card_last4: Optional[str]
    billing_cycle_start: Optional[str]
    billing_cycle_end: Optional[str]
    payment_due_date: Optional[str]
    statement_balance: Optional[float]

    def as_dict(self) -> Dict[str, Optional[str]]:
        return {
            "issuer_name": self.issuer_name,
            "card_last4": self.card_last4,
            "billing_cycle_start": self.billing_cycle_start,
            "billing_cycle_end": self.billing_cycle_end,
            "payment_due_date": self.payment_due_date,
            "statement_balance": self.statement_balance,
        }


class BaseExtractor:
    issuer_name: str = "Unknown"

    def extract(self, text: str) -> ParsedStatement:
        start, end = self.extract_billing_cycle(text)
        return ParsedStatement(
            issuer_name=self.issuer_name,
            card_last4=self.extract_card_last4(text),
            billing_cycle_start=start,
            billing_cycle_end=end,
            payment_due_date=self.extract_payment_due_date(text),
            statement_balance=self.extract_statement_balance(text),
        )

    def extract_card_last4(self, text: str) -> Optional[str]:
        # More specific patterns to avoid false positives
        patterns = [
            # Card Number with masking
            r"(?:Card\s*Number|Card\s*No\.|Account\s*Number|Acct\s*\#)[^\n\r]*?(?:x{4,}|\*{4,}|\u2022{4,}|\*\*\*\*)\s*(\d{4})\b",
            # Explicit "ending in" patterns
            r"\b(?:ending\s+in|last\s*4\s*digits\s*:\s*|last\s*four\s*digits\s*:\s*)(\d{4})\b",
            # Full card number pattern (16 digits with spaces/dashes)
            r"\b(\d{4})[\s\-]?\d{4}[\s\-]?\d{4}[\s\-]?\d{4}\b",
            # Masked card with specific patterns
            r"(?:xxxx|XXXX|\*\*\*\*|\u2022\u2022\u2022\u2022)\s*(\d{4})\b",
            # Card ending patterns
            r"Card\s*ending\s*in\s*(\d{4})\b",
        ]
        return first_group_match(text, patterns)

    def extract_billing_cycle(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        range_patterns = [
            r"(?:Billing\s*(?:Period|Cycle)[^\n\r]*?:?\s*)?([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s*[–—-]\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
            r"Statement\s*Period\s*:?\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s*(?:to|through|thru)\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        ]
        for pat in range_patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                start_raw, end_raw = m.group(1), m.group(2)
                return normalize_date(start_raw), normalize_date(end_raw)
        return None, None

    def extract_payment_due_date(self, text: str) -> Optional[str]:
        patterns = [
            r"Payment\s*Due\s*Date\s*:?\s*([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
            r"Due\s*Date\s*:?\s*([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        ]
        date_str = first_group_match(text, patterns)
        return normalize_date(date_str) if date_str else None

    def extract_statement_balance(self, text: str) -> Optional[float]:
        patterns = [
            r"(?:New\s*Balance|Statement\s*Balance)\s*:?\s*\$?\s*([-+,\d\.]+)",
            r"Total\s*Balance\s*:?\s*\$?\s*([-+,\d\.]+)",
        ]
        amt = first_group_match(text, patterns)
        return normalize_amount(amt)


class AmexExtractor(BaseExtractor):
    issuer_name = "American Express"

    def extract_card_last4(self, text: str) -> Optional[str]:
        patterns = [
            r"Ending\s*in\s*(\d{4})",
            r"Card\s*Number\s*\*{4,}\s*(\d{4})",
            r"Account\s*Number\s*\*{4,}\s*(\d{4})",
            r"xxxx\s*(\d{4})",
            r"XXXX\s*(\d{4})",
            r"Member\s+Since\s+\d{4}.*?(\d{4})\b",  # Sometimes last 4 digits appear near member since
        ]
        return first_group_match(text, patterns) or super().extract_card_last4(text)

    def extract_statement_balance(self, text: str) -> Optional[float]:
        patterns = [
            r"New\s*Balance\s*\$\s*([-+,\d\.]+)",
            r"Statement\s*Balance\s*\$\s*([-+,\d\.]+)",
        ]
        amt = first_group_match(text, patterns)
        return normalize_amount(amt) or super().extract_statement_balance(text)


class ChaseExtractor(BaseExtractor):
    issuer_name = "Chase"

    def extract_card_last4(self, text: str) -> Optional[str]:
        patterns = [
            r"Account\s*ending\s*in\s*(\d{4})",
            r"Card\s*ending\s*in\s*(\d{4})",
            r"xxxx\s*(\d{4})",
            r"XXXX\s*(\d{4})",
            r"Account\s*Number\s*\*{4,}\s*(\d{4})",
        ]
        return first_group_match(text, patterns) or super().extract_card_last4(text)

    def extract_payment_due_date(self, text: str) -> Optional[str]:
        patterns = [
            r"Payment\s*Due\s*Date\s*:?\s*([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})",
        ]
        date_str = first_group_match(text, patterns)
        return normalize_date(date_str) or super().extract_payment_due_date(text)


class CitiExtractor(BaseExtractor):
    issuer_name = "Citi"

    def extract_card_last4(self, text: str) -> Optional[str]:
        patterns = [
            r"Account\s*number\s*ending\s*in\s*(\d{4})",
        ]
        return first_group_match(text, patterns) or super().extract_card_last4(text)


class CapitalOneExtractor(BaseExtractor):
    issuer_name = "Capital One"

    def extract_statement_balance(self, text: str) -> Optional[float]:
        patterns = [
            r"Statement\s*Balance\s*:?\s*\$?\s*([-+,\d\.]+)",
        ]
        amt = first_group_match(text, patterns)
        return normalize_amount(amt) or super().extract_statement_balance(text)


class BofAExtractor(BaseExtractor):
    issuer_name = "Bank of America"

    def extract_payment_due_date(self, text: str) -> Optional[str]:
        patterns = [
            r"Payment\s*Due\s*Date\s*:?\s*([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        ]
        date_str = first_group_match(text, patterns)
        return normalize_date(date_str) or super().extract_payment_due_date(text)


ISSUER_EXTRACTORS = {
    "American Express": AmexExtractor(),
    "Chase": ChaseExtractor(),
    "Citi": CitiExtractor(),
    "Capital One": CapitalOneExtractor(),
    "Bank of America": BofAExtractor(),
}


def normalize_date(s: Optional[str]) -> Optional[str]:
    if not s or not s.strip():
        return None
    
    # Clean the input string
    s = s.strip()
    
    # Handle common date formats more explicitly
    date_patterns = [
        # MM/DD/YYYY or MM/DD/YY
        r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$",
        # DD/MM/YYYY or DD/MM/YY  
        r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$",
        # YYYY-MM-DD
        r"^(\d{4})-(\d{1,2})-(\d{1,2})$",
        # Month DD, YYYY
        r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$",
        # DD Month YYYY
        r"^(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})$",
    ]
    
    for pattern in date_patterns:
        match = re.match(pattern, s)
        if match:
            try:
                if pattern.startswith(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$"):
                    # Handle MM/DD/YYYY or DD/MM/YYYY ambiguity
                    month, day, year = match.groups()
                    if len(year) == 2:
                        year = "20" + year if int(year) < 50 else "19" + year
                    
                    # Try MM/DD/YYYY first, then DD/MM/YYYY
                    for fmt in ["%m/%d/%Y", "%d/%m/%Y"]:
                        try:
                            dt = datetime.strptime(f"{month}/{day}/{year}", fmt)
                            return dt.strftime("%Y-%m-%d")
                        except ValueError:
                            continue
                elif pattern.startswith(r"^(\d{4})-(\d{1,2})-(\d{1,2})$"):
                    # YYYY-MM-DD format
                    year, month, day = match.groups()
                    dt = datetime(int(year), int(month), int(day))
                    return dt.strftime("%Y-%m-%d")
                elif pattern.startswith(r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$"):
                    # Month DD, YYYY format
                    month_name, day, year = match.groups()
                    dt = datetime.strptime(f"{month_name} {day} {year}", "%B %d %Y")
                    return dt.strftime("%Y-%m-%d")
                elif pattern.startswith(r"^(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})$"):
                    # DD Month YYYY format
                    day, month_name, year = match.groups()
                    dt = datetime.strptime(f"{day} {month_name} {year}", "%d %B %Y")
                    return dt.strftime("%Y-%m-%d")
            except (ValueError, TypeError):
                continue
    
    # Fallback to dateparser for complex formats
    try:
        dt = dateparser.parse(s, settings={
            "PREFER_DAY_OF_MONTH": "first",
            "PREFER_DATES_FROM": "past",
            "RELATIVE_BASE": datetime.now()
        })
        if dt and dt.year > 1900 and dt.year < 2100:  # Reasonable year range
            return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    
    return None


def normalize_amount(s: Optional[str]) -> Optional[float]:
    if not s or not s.strip():
        return None
    
    # Clean the input string
    cleaned = s.strip()
    
    # Handle parentheses as negative amounts
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    
    # Remove common currency symbols and formatting
    cleaned = re.sub(r'[$,\s]', '', cleaned)
    
    # Handle different negative indicators
    if cleaned.startswith('-') or cleaned.endswith('-'):
        # Already has negative sign
        pass
    elif cleaned.startswith('+'):
        # Remove positive sign
        cleaned = cleaned[1:]
    
    # Extract numeric value with decimal
    amount_match = re.search(r'([-+]?\d+\.?\d*)', cleaned)
    if not amount_match:
        return None
    
    try:
        amount = float(amount_match.group(1))
        
        # Validate reasonable amount range (not too large or small)
        if abs(amount) > 1000000:  # More than 1 million
            return None
        if abs(amount) < 0.01 and amount != 0:  # Less than 1 cent (but not zero)
            return None
            
        return amount
    except (ValueError, OverflowError):
        return None


def first_group_match(text: str, patterns: List[str]) -> Optional[str]:
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return None


def detect_issuer(text: str) -> Optional[str]:
    # First, look for exact matches in the first few lines (most reliable)
    first_lines = "\n".join(text.splitlines()[:20])
    
    # Check for specific issuer patterns with higher confidence
    issuer_patterns = {
        "American Express": [
            r"American\s+Express",
            r"AMEX",
            r"americanexpress\.com",
            r"Member\s+Since\s+\d{4}",
            r"Platinum\s+Card",
            r"Gold\s+Card",
            r"Blue\s+Card"
        ],
        "Chase": [
            r"Chase\s+Bank",
            r"JPMorgan\s+Chase",
            r"chase\.com",
            r"Chase\s+Sapphire",
            r"Chase\s+Freedom",
            r"Chase\s+Slate"
        ],
        "Citi": [
            r"Citibank",
            r"citi\.com",
            r"Citi\s+Card",
            r"Citi\s+Double\s+Cash",
            r"Citi\s+Rewards"
        ],
        "Capital One": [
            r"Capital\s+One",
            r"capitalone\.com",
            r"Capital\s+One\s+Card",
            r"Venture\s+Card",
            r"Quicksilver\s+Card"
        ],
        "Bank of America": [
            r"Bank\s+of\s+America",
            r"bankofamerica\.com",
            r"BofA",
            r"Bank\s+of\s+America,\s*N\.A\.",
            r"Cash\s+Rewards\s+Card"
        ]
    }
    
    # Check patterns with higher confidence
    for issuer, patterns in issuer_patterns.items():
        for pattern in patterns:
            if re.search(pattern, first_lines, re.IGNORECASE):
                return issuer
    
    # Fallback to keyword matching (less reliable)
    for issuer, keywords in ISSUER_KEYWORDS.items():
        for kw in keywords:
            if kw.lower() in first_lines.lower():
                return issuer
    
    # Last resort: fuzzy matching on header
    header = "\n".join(text.splitlines()[:50])
    choices = list(ISSUER_KEYWORDS.keys())
    result = process.extractOne(header, choices, scorer=fuzz.partial_ratio)
    if result and result[1] >= 80:  # Higher threshold
        return result[0]
    
    return None


def extract_text_from_pdf(source: Union[Path, BytesIO], password: Optional[str] = None) -> str:
    chunks: List[str] = []
    open_kwargs = {}
    if password:
        open_kwargs["password"] = password
    with pdfplumber.open(source, **open_kwargs) as pdf:
        for page in pdf.pages:
            try:
                chunks.append(page.extract_text() or "")
            except Exception:
                chunks.append("")
    return "\n".join(chunks)


def parse_pdf(path: Union[Path, BytesIO], password: Optional[str] = None, issuer_hint: Optional[str] = None) -> ParsedStatement:
    text = extract_text_from_pdf(path, password=password)
    issuer = issuer_hint if issuer_hint in SUPPORTED_ISSUERS else (detect_issuer(text) or "Unknown")
    extractor = ISSUER_EXTRACTORS.get(issuer, BaseExtractor())
    parsed = extractor.extract(text)
    if not parsed.issuer_name or parsed.issuer_name == "Unknown":
        parsed.issuer_name = issuer
    return parsed


# ----------------------- Enhanced Column Detection -----------------------

def _looks_like_date(s: str) -> bool:
    """Check if string looks like a date."""
    if not s or len(s.strip()) < 5:
        return False
    return bool(re.match(r"^(?:[A-Za-z]{3,9}\s+\d{1,2},?\s*\d{2,4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})$", s.strip()))


def _looks_like_amount(s: str) -> bool:
    """Check if string looks like a monetary amount."""
    if not s:
        return False
    return bool(re.match(r"^\(?\$?[-+]?\d{1,3}(?:,?\d{3})*(?:\.\d{2})\)?$", s.strip()))


def _is_likely_header_row(cells: List[str]) -> bool:
    """Determine if a row is likely a header based on content patterns."""
    if not cells or len(cells) < 2:
        return False
    
    header_keywords = [
        "date", "trans", "transaction", "post", "posting", "description", 
        "merchant", "amount", "debit", "credit", "balance", "category",
        "reference", "ref", "type", "payee", "details", "memo", "fee"
    ]
    
    # Check if cells contain header-like words
    header_score = 0
    for cell in cells:
        cell_lower = cell.lower().strip()
        if any(kw in cell_lower for kw in header_keywords):
            header_score += 1
        # Headers usually don't contain dates or amounts
        if _looks_like_date(cell) or _looks_like_amount(cell):
            return False
    
    # If more than 40% of cells look like headers, it's likely a header row
    return header_score >= max(2, len(cells) * 0.4)


def _normalize_header(header: str) -> str:
    """Normalize header name for consistency."""
    if not header:
        return ""
    # Remove special characters and extra spaces
    normalized = re.sub(r"[^\w\s]", " ", header.lower()).strip()
    normalized = re.sub(r"\s+", "_", normalized)
    return normalized


def _map_headers_smart(headers: List[str]) -> Dict[str, int]:
    """Smart header mapping with canonical field names."""
    mapping: Dict[str, int] = {}
    
    # Canonical field mappings with priority
    canonical_patterns = {
        "transaction_date": ["trans date", "transaction date", "tran date", "date", "trans_date"],
        "post_date": ["post date", "posting date", "posted date", "posted", "post_date"],
        "description": ["description", "merchant", "payee", "merchant name", "payee name", "details", "detail"],
        "amount": ["amount", "total", "amt", "transaction amount", "trans amount"],
        "debit": ["debit", "debit amount", "charges", "charge", "purchases", "purchase"],
        "credit": ["credit", "credit amount", "payments", "payment", "refunds", "refund"],
        "category": ["category", "type", "merchant category", "transaction type", "trans type"],
        "reference": ["reference", "ref", "ref no", "reference number", "transaction id", "trans id"],
        "balance": ["balance", "running balance", "account balance", "new balance"],
        "memo": ["memo", "note", "notes", "comment", "remarks"],
        "reward": ["reward", "rewards", "reward points", "reward points", "reward points", "reward points"],
    }
    
    # Track which indices have been assigned
    assigned_indices = set()
    
    for idx, header in enumerate(headers):
        if not header or not header.strip():
            continue
            
        header_clean = _normalize_header(header)
        
        # Try to match against canonical patterns
        matched = False
        for canonical_name, patterns in canonical_patterns.items():
            if matched:
                break
            for pattern in patterns:
                pattern_clean = _normalize_header(pattern)
                if pattern_clean in header_clean or header_clean in pattern_clean:
                    if canonical_name not in mapping:
                        mapping[canonical_name] = idx
                        assigned_indices.add(idx)
                        matched = True
                        break
        
        # If no canonical match, use the cleaned header name
        if not matched and idx not in assigned_indices:
            if header_clean and header_clean not in mapping.values():
                mapping[header_clean] = idx
                assigned_indices.add(idx)
    
    return mapping


def _detect_headers_across_pages(pdf, password: Optional[str] = None) -> Tuple[Optional[Dict[str, int]], int, int]:
    """
    Scan first few pages to detect header row and its structure.
    Returns: (header_mapping, page_number_where_found, number_of_columns)
    """
    open_kwargs = {}
    if password:
        open_kwargs["password"] = password
    
    # Check first 5 pages for headers
    max_pages_to_check = min(5, len(pdf.pages))
    
    for page_num in range(max_pages_to_check):
        page = pdf.pages[page_num]
        
        try:
            tables = page.extract_tables() or []
        except Exception:
            tables = []
        
        # Check tables for headers
        for table in tables:
            if not table or len(table) < 2:
                continue
            
            # Check first few rows for headers
            for row_idx in range(min(3, len(table))):
                row = table[row_idx]
                cells = [str(c).strip() if c is not None else "" for c in row]
                
                if _is_likely_header_row(cells):
                    header_map = _map_headers_smart(cells)
                    if header_map and len(header_map) >= 2:  # At least 2 columns identified
                        num_cols = len([c for c in cells if c.strip()])
                        return header_map, page_num, num_cols
        
        # If no table headers found, try text-based detection
        try:
            text = page.extract_text() or ""
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            
            for line in lines[:20]:  # Check first 20 lines
                # Split by multiple spaces or tabs
                cells = re.split(r'\s{3,}|\t+', line)
                if len(cells) >= 2 and _is_likely_header_row(cells):
                    header_map = _map_headers_smart(cells)
                    if header_map and len(header_map) >= 2:
                        num_cols = len([c for c in cells if c.strip()])
                        return header_map, page_num, num_cols
        except Exception:
            pass
    
    return None, -1, 0


def _extract_table_cells_robust(table_row: List) -> List[str]:
    """
    Robustly extract cells from a table row, handling None and empty values.
    """
    cells = []
    for cell in table_row:
        if cell is None:
            cells.append("")
        else:
            # Convert to string and clean
            cell_str = str(cell).strip()
            # Remove extra whitespace and normalize
            cell_str = re.sub(r'\s+', ' ', cell_str)
            cells.append(cell_str)
    
    # Remove trailing empty cells
    while cells and not cells[-1]:
        cells.pop()
    
    return cells


def _align_cells_to_structure(cells: List[str], num_expected_cols: int) -> List[str]:
    """
    Align cells to match expected column structure.
    This handles cases where PDF extraction might merge or split cells.
    """
    if not cells:
        return [""] * max(1, num_expected_cols)
    
    if len(cells) == num_expected_cols:
        return cells
    
    # If we have fewer cells, pad with empty strings
    if len(cells) < num_expected_cols:
        return cells + [""] * (num_expected_cols - len(cells))
    
    # If we have more cells, try to intelligently handle
    if len(cells) > num_expected_cols:
        # Check if the last few cells are empty and can be removed
        non_empty_count = sum(1 for c in cells if c.strip())
        if non_empty_count <= num_expected_cols:
            # Keep only the first num_expected_cols cells
            return cells[:num_expected_cols]
        else:
            # Try to merge description fields that might have been split
            # Look for cells that don't look like dates or amounts
            merged_cells = []
            i = 0
            while i < len(cells) and len(merged_cells) < num_expected_cols:
                cell = cells[i]
                if _looks_like_date(cell) or _looks_like_amount(cell):
                    # Keep date/amount cells as-is
                    merged_cells.append(cell)
                    i += 1
                else:
                    # This might be a description - try to merge with following non-date/amount cells
                    description_parts = [cell]
                    i += 1
                    while (i < len(cells) and 
                           len(merged_cells) + 1 < num_expected_cols and
                           not _looks_like_date(cells[i]) and 
                           not _looks_like_amount(cells[i])):
                        description_parts.append(cells[i])
                        i += 1
                    merged_cells.append(" ".join(description_parts))
            
            # Pad if needed
            while len(merged_cells) < num_expected_cols:
                merged_cells.append("")
            
            return merged_cells
    
    return cells


def _extract_row_with_headers(cells: List[str], header_map: Dict[str, int], num_expected_cols: int, issuer_name: str, card_last4: str, page_num: int) -> Optional[Dict[str, str]]:
    """
    Extract a transaction row using detected headers.
    Handles cases where column structure is consistent even without repeated headers.
    """
    # Ensure cells are aligned to expected structure
    aligned_cells = _align_cells_to_structure(cells, num_expected_cols)
    
    row_data = {
        "issuer_name": issuer_name or "Unknown",
        "card_last4": card_last4 or "",
        "page": str(page_num),
    }
    
    # Debug: Check if all data is being crammed into one cell
    non_empty_cells = [c for c in aligned_cells if c.strip()]
    if len(non_empty_cells) == 1 and len(aligned_cells) > 1:
        # All data in one cell - try to split it
        single_cell = non_empty_cells[0]
        
        # Try to split by multiple spaces or tabs
        split_cells = re.split(r'\s{2,}|\t+', single_cell)
        if len(split_cells) >= 2:
            aligned_cells = _align_cells_to_structure(split_cells, num_expected_cols)
    
    # Extract data based on header mapping
    for field_name, col_idx in header_map.items():
        if col_idx < len(aligned_cells):
            value = aligned_cells[col_idx].strip()
            if value:
                # Clean and validate the value
                cleaned_value = _clean_field_value(value, field_name)
                if cleaned_value:
                    row_data[field_name] = cleaned_value
    
    # Validate essential fields
    date_val = None
    amount_val = None
    
    # Try to get date from various possible columns
    for date_field in ["transaction_date", "date", "trans_date", "post_date"]:
        if date_field in row_data:
            date_val = normalize_date(row_data[date_field])
            if date_val:
                row_data["date"] = date_val
                break
    
    # If no date found, try to extract from any field
    if date_val is None:
        for field_name, value in row_data.items():
            if _looks_like_date(value):
                date_val = normalize_date(value)
                if date_val:
                    row_data["date"] = date_val
                    break
    
    # Try to get amount
    if "amount" in row_data:
        amount_val = normalize_amount(row_data["amount"])
    elif "debit" in row_data and row_data.get("debit"):
        debit_val = normalize_amount(row_data["debit"])
        credit_val = normalize_amount(row_data.get("credit", ""))
        if debit_val is not None:
            amount_val = abs(debit_val)
        elif credit_val is not None:
            amount_val = -abs(credit_val)
    elif "credit" in row_data and row_data.get("credit"):
        credit_val = normalize_amount(row_data["credit"])
        if credit_val is not None:
            amount_val = -abs(credit_val)
    
    # If no amount found, try to extract from any field
    if amount_val is None:
        for field_name, value in row_data.items():
            if _looks_like_amount(value):
                amount_val = normalize_amount(value)
                if amount_val is not None:
                    row_data["amount"] = f"{amount_val:.2f}"
                    break
    
    # Must have date and amount
    if date_val is None or amount_val is None:
        return None
    
    # Standardize output
    row_data["date"] = date_val
    row_data["amount"] = f"{amount_val:.2f}"
    row_data["type"] = "credit" if amount_val < 0 else "debit"
    
    # Add description if missing
    if "description" not in row_data:
        # Try to find a description field
        for field_name in ["merchant", "payee", "details", "detail"]:
            if field_name in row_data and row_data[field_name]:
                row_data["description"] = row_data[field_name]
                break
    
    return row_data


def _clean_field_value(value: str, field_name: str) -> str:
    """Clean and validate field values based on their type."""
    if not value or not value.strip():
        return ""
    
    cleaned = value.strip()
    
    # Field-specific cleaning
    if field_name in ["description", "merchant", "payee", "details", "detail"]:
        # Clean description fields
        cleaned = re.sub(r'\s+', ' ', cleaned)  # Normalize whitespace
        cleaned = cleaned[:200]  # Limit length
    elif field_name in ["reference", "ref", "transaction_id", "trans_id"]:
        # Clean reference fields
        cleaned = re.sub(r'[^\w\-]', '', cleaned)  # Keep only alphanumeric and hyphens
    elif field_name in ["category", "type", "merchant_category"]:
        # Clean category fields
        cleaned = cleaned.title()  # Title case
    elif field_name in ["memo", "note", "notes", "comment"]:
        # Clean memo fields
        cleaned = re.sub(r'\s+', ' ', cleaned)
        cleaned = cleaned[:100]  # Limit length
    
    return cleaned


# ----------------------- Enhanced Transaction Extraction -----------------------

def extract_transactions(source: Union[Path, BytesIO], password: Optional[str] = None, issuer_hint: Optional[str] = None) -> List[Dict[str, Optional[str]]]:
    """
    Enhanced transaction extraction with dynamic column detection across pages.
    Column headers detected once are applied to all subsequent pages.
    """
    # Parse header info once
    header = parse_pdf(source, password=password, issuer_hint=issuer_hint)
    issuer_name = header.issuer_name
    card_last4 = header.card_last4

    rows: List[Dict[str, Optional[str]]] = []
    
    open_kwargs = {}
    if password:
        open_kwargs["password"] = password
    
    with pdfplumber.open(source, **open_kwargs) as pdf:
        # Step 1: Detect headers across first few pages
        detected_headers, header_page, num_cols = _detect_headers_across_pages(pdf, password)
        
        # Use a safe logging function that works in both CLI and Streamlit contexts
        def safe_log(message: str) -> None:
            try:
                click.echo(message)
            except:
                # If click is not available (e.g., in Streamlit), just pass
                pass
        
        if detected_headers:
            safe_log(f"✓ Detected {len(detected_headers)} columns on page {header_page + 1}: {list(detected_headers.keys())}")
            safe_log(f"  Total columns in table: {num_cols}")
            safe_log(f"  Applying this structure to all pages...")
        else:
            safe_log("⚠ No clear column headers detected, using heuristic extraction")
        
        # Step 2: Extract transactions from all pages using detected header structure
        for page_number, page in enumerate(pdf.pages, start=1):
            # Extract from tables
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
            
            for table in tables:
                if not table or len(table) < 1:
                    continue
                
                # If we have detected headers from earlier pages, use them for ALL pages
                if detected_headers:
                    # Skip header row if it appears on this page
                    start_row = 0
                    if len(table) > 0:
                        first_row = _extract_table_cells_robust(table[0])
                        if _is_likely_header_row(first_row):
                            start_row = 1
                            safe_log(f"  Page {page_number}: Skipping repeated header row")
                    
                    # Process all data rows using the persistent header structure
                    for row_idx, row in enumerate(table[start_row:], start=start_row):
                        cells = _extract_table_cells_robust(row)
                        
                        if not any(cells):
                            continue
                        
                        # Skip if it looks like a header row (in case headers repeat)
                        if _is_likely_header_row(cells):
                            continue
                        
                        # Debug output for troubleshooting
                        if row_idx == start_row and page_number > 1:
                            safe_log(f"  Page {page_number}: First data row has {len(cells)} cells, expected {num_cols}")
                            if len(cells) != num_cols:
                                safe_log(f"    Warning: Cell count mismatch!")
                                safe_log(f"    Cells: {cells[:3]}...")  # Show first 3 cells
                        
                        # Use the header structure detected from the first occurrence
                        row_data = _extract_row_with_headers(
                            cells, 
                            detected_headers, 
                            num_cols,
                            issuer_name, 
                            card_last4, 
                            page_number
                        )
                        
                        if row_data:
                            row_data["source"] = "table_with_headers"
                            rows.append(row_data)
                
                else:
                    # No headers detected - check if this page has headers
                    start_row = 0
                    page_headers = None
                    
                    if len(table) > 0:
                        first_row = _extract_table_cells_robust(table[0])
                        if _is_likely_header_row(first_row):
                            page_headers = _map_headers_smart(first_row)
                            if page_headers and len(page_headers) >= 2:
                                # Found headers on this page - use them for this page's data
                                page_num_cols = len([c for c in first_row if c.strip()])
                                start_row = 1
                    
                    # Process data rows
                    for row in table[start_row:]:
                        cells = _extract_table_cells_robust(row)
                        
                        if not any(cells):
                            continue
                        
                        # Skip if it looks like a header row
                        if _is_likely_header_row(cells):
                            continue
                        
                        if page_headers:
                            # Use headers found on this page
                            row_data = _extract_row_with_headers(
                                cells, 
                                page_headers, 
                                page_num_cols if 'page_num_cols' in locals() else 0,
                                issuer_name, 
                                card_last4, 
                                page_number
                            )
                            if row_data:
                                row_data["source"] = "table_with_headers"
                                rows.append(row_data)
                        else:
                            # Fallback to heuristic extraction
                            row_data = _extract_row_heuristic(cells, issuer_name, card_last4, page_number)
                            if row_data:
                                row_data["source"] = "table_heuristic"
                                rows.append(row_data)
            
            # Text-based fallback extraction (only if no table data found on this page)
            if not any(r for r in rows if r.get("page") == str(page_number) and r.get("source", "").startswith("table")):
                try:
                    page_text = page.extract_text() or ""
                except Exception:
                    page_text = ""
                
                if page_text:
                    text_rows = _extract_from_text(page_text, issuer_name, card_last4, page_number, detected_headers)
                    rows.extend(text_rows)
    
    # Remove duplicates based on date, description, and amount
    unique_rows = _deduplicate_transactions(rows)
    
    return unique_rows


def _extract_row_heuristic(cells: List[str], issuer_name: str, card_last4: str, page_num: int) -> Optional[Dict[str, str]]:
    """Heuristic extraction when headers are not clear."""
    row_data = {
        "issuer_name": issuer_name or "Unknown",
        "card_last4": card_last4 or "",
        "page": str(page_num),
    }
    
    date_found = False
    amount_found = False
    description_parts = []
    
    for i, cell in enumerate(cells):
        if not cell.strip():
            continue
        
        # Date detection
        if not date_found and _looks_like_date(cell):
            date_val = normalize_date(cell)
            if date_val:
                row_data["date"] = date_val
                date_found = True
                continue
        
        # Amount detection
        if _looks_like_amount(cell):
            amt_val = normalize_amount(cell)
            if amt_val is not None:
                if not amount_found:
                    row_data["amount"] = f"{amt_val:.2f}"
                    row_data["type"] = "credit" if amt_val < 0 else "debit"
                    amount_found = True
                else:
                    # Store additional amounts with index
                    row_data[f"amount_{i}"] = f"{amt_val:.2f}"
                continue
        
        # Description (longer text that's not date or amount)
        if (len(cell) > 3 and 
            not _looks_like_date(cell) and 
            not _looks_like_amount(cell) and
            not cell.isdigit()):
            description_parts.append(cell)
    
    # Combine description parts
    if description_parts:
        row_data["description"] = " ".join(description_parts)
    
    # Must have date and amount
    if not date_found or not amount_found:
        return None
    
    return row_data


def _extract_from_text(text: str, issuer_name: str, card_last4: str, page_num: int, headers: Optional[Dict[str, int]]) -> List[Dict[str, str]]:
    """Extract transactions from raw text."""
    rows = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    
    for line in lines:
        # Skip lines that look like headers
        if _is_likely_header_row(re.split(r'\s{2,}|\t+', line)):
            continue
        
        # Skip very short lines or lines that are just numbers
        if len(line) < 10 or line.isdigit():
            continue
        
        # Multiple patterns for different text formats
        patterns = [
            # Pattern 1: Date Description Amount
            r"^(?P<date>[A-Za-z]{3,9}\s+\d{1,2},?\s*\d{2,4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s+(?P<desc>.+?)\s+(?P<amt>\(?\$?[-+]?\d{1,3}(?:,?\d{3})*(?:\.\d{2})\)?)$",
            # Pattern 2: Date Amount Description
            r"^(?P<date>[A-Za-z]{3,9}\s+\d{1,2},?\s*\d{2,4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s+(?P<amt>\(?\$?[-+]?\d{1,3}(?:,?\d{3})*(?:\.\d{2})\)?)\s+(?P<desc>.+)$",
            # Pattern 3: Amount Date Description
            r"^(?P<amt>\(?\$?[-+]?\d{1,3}(?:,?\d{3})*(?:\.\d{2})\)?)\s+(?P<date>[A-Za-z]{3,9}\s+\d{1,2},?\s*\d{2,4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s+(?P<desc>.+)$",
        ]
        
        for pattern in patterns:
            m = re.match(pattern, line)
            if m:
                date_val = normalize_date(m.group("date"))
                amt_val = normalize_amount(m.group("amt"))
                desc = m.group("desc").strip()
                
                # Clean description
                desc = re.sub(r'\s+', ' ', desc)
                desc = desc[:200]  # Limit length
                
                if date_val and amt_val is not None and desc:
                    rows.append({
                        "issuer_name": issuer_name or "Unknown",
                        "card_last4": card_last4 or "",
                        "date": date_val,
                        "description": desc,
                        "amount": f"{amt_val:.2f}",
                        "type": "credit" if amt_val < 0 else "debit",
                        "page": str(page_num),
                        "source": "text",
                    })
                    break  # Found a match, move to next line
    
    return rows


def _deduplicate_transactions(rows: List[Dict[str, Optional[str]]]) -> List[Dict[str, Optional[str]]]:
    """Remove duplicate transactions based on key fields."""
    seen = set()
    unique = []
    
    for row in rows:
        # Create a key from essential fields
        date = row.get("date", "")
        description = row.get("description", "").strip()
        amount = row.get("amount", "")
        
        # Normalize description for better matching
        desc_normalized = re.sub(r'\s+', ' ', description.lower())[:50]
        
        key = (date, desc_normalized, amount)
        
        if key not in seen:
            seen.add(key)
            unique.append(row)
        else:
            # If we have a duplicate, keep the one with more complete data
            existing_idx = next(i for i, r in enumerate(unique) if (
                r.get("date", "") == date and
                re.sub(r'\s+', ' ', r.get("description", "").strip().lower())[:50] == desc_normalized and
                r.get("amount", "") == amount
            ))
            
            existing = unique[existing_idx]
            current_completeness = sum(1 for v in row.values() if v and str(v).strip())
            existing_completeness = sum(1 for v in existing.values() if v and str(v).strip())
            
            if current_completeness > existing_completeness:
                unique[existing_idx] = row
    
    return unique


# ----------------------- CLI Commands -----------------------

@click.group()
def cli() -> None:
    """Credit Card Statement PDF Parser"""
    pass


@cli.command("parse")
@click.argument("pdf_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--out", "out_path", type=click.Path(dir_okay=False, path_type=Path), help="Write JSON to file")
@click.option("--password", "password", default=None, help="PDF password if protected")
@click.option("--issuer", "issuer_hint", type=click.Choice(SUPPORTED_ISSUERS), default=None, help="Hint issuer to improve accuracy")
def parse_single(pdf_path: Path, out_path: Optional[Path], password: Optional[str], issuer_hint: Optional[str]) -> None:
    """Parse a single PDF and print or write JSON."""
    result = parse_pdf(pdf_path, password=password, issuer_hint=issuer_hint).as_dict()
    if out_path:
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        click.echo(f"Wrote JSON to {out_path}")
    else:
        click.echo(json.dumps(result, indent=2))


@cli.command("parse-batch")
@click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--csv", "csv_path", type=click.Path(dir_okay=False, path_type=Path), help="Write CSV to file")
@click.option("--glob", "pattern", default="*.pdf", help="Glob for PDFs (default: *.pdf)")
@click.option("--password", "password", default=None, help="PDF password if protected (applied to all)")
@click.option("--issuer", "issuer_hint", type=click.Choice(SUPPORTED_ISSUERS), default=None, help="Hint issuer to improve accuracy")
def parse_batch(folder: Path, csv_path: Optional[Path], pattern: str, password: Optional[str], issuer_hint: Optional[str]) -> None:
    """Parse all PDFs in a folder and print JSON lines or write CSV."""
    files = sorted(folder.rglob(pattern))
    rows: List[Dict[str, Optional[str]]] = []
    for f in files:
        try:
            parsed = parse_pdf(f, password=password, issuer_hint=issuer_hint).as_dict()
            parsed["file"] = str(f)
            rows.append(parsed)
        except Exception as e:
            rows.append({
                "file": str(f),
                "issuer_name": None,
                "card_last4": None,
                "billing_cycle_start": None,
                "billing_cycle_end": None,
                "payment_due_date": None,
                "statement_balance": None,
                "error": str(e),
            })
    if csv_path:
        write_csv(csv_path, rows)
        click.echo(f"Wrote CSV to {csv_path} ({len(rows)} rows)")
    else:
        for r in rows:
            click.echo(json.dumps(r, indent=2))


@cli.command("extract-csv")
@click.argument("pdf_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Path to write transactions CSV")
@click.option("--password", "password", default=None, help="PDF password if protected")
@click.option("--issuer", "issuer_hint", type=click.Choice(SUPPORTED_ISSUERS), default=None, help="Hint issuer to improve accuracy")
def extract_csv(pdf_path: Path, out_path: Path, password: Optional[str], issuer_hint: Optional[str]) -> None:
    """Extract transactions to CSV with dynamic column detection."""
    click.echo(f"\n📄 Processing: {pdf_path}")
    rows = extract_transactions(pdf_path, password=password, issuer_hint=issuer_hint)
    
    if not rows:
        click.echo("❌ No transactions detected.")
        return
    
    _write_transactions_csv(out_path, rows)
    click.echo(f"✅ Wrote {len(rows)} transactions to {out_path}")
    
    # Show column summary
    all_columns = set()
    for row in rows:
        all_columns.update(row.keys())
    click.echo(f"📊 Columns detected: {', '.join(sorted(all_columns))}")


@cli.command("extract-batch")
@click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--out", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Path to write combined transactions CSV")
@click.option("--glob", "pattern", default="*.pdf", help="Glob for PDFs (default: *.pdf)")
@click.option("--password", "password", default=None, help="PDF password if protected (applied to all)")
@click.option("--issuer", "issuer_hint", type=click.Choice(SUPPORTED_ISSUERS), default=None, help="Hint issuer to improve accuracy")
def extract_batch(folder: Path, out_path: Path, pattern: str, password: Optional[str], issuer_hint: Optional[str]) -> None:
    """Extract transactions from multiple PDFs into a single CSV."""
    files = sorted(folder.rglob(pattern))
    
    if not files:
        click.echo(f"❌ No PDF files found matching pattern: {pattern}")
        return
    
    click.echo(f"\n📁 Found {len(files)} PDF file(s)")
    
    all_rows: List[Dict[str, Optional[str]]] = []
    
    for f in files:
        try:
            click.echo(f"\n📄 Processing: {f.name}")
            rows = extract_transactions(f, password=password, issuer_hint=issuer_hint)
            
            # Add source file to each row
            for row in rows:
                row["source_file"] = f.name
            
            all_rows.extend(rows)
            click.echo(f"  ✓ Extracted {len(rows)} transactions")
            
        except Exception as e:
            click.echo(f"  ✗ Error: {str(e)}")
    
    if not all_rows:
        click.echo("\n❌ No transactions extracted from any files")
        return
    
    _write_transactions_csv(out_path, all_rows)
    click.echo(f"\n✅ Wrote {len(all_rows)} total transactions to {out_path}")
    
    # Show summary statistics
    all_columns = set()
    for row in all_rows:
        all_columns.update(row.keys())
    click.echo(f"📊 Total columns: {len(all_columns)}")
    click.echo(f"📊 Columns: {', '.join(sorted(all_columns))}")


def write_csv(path: Path, rows: List[Dict[str, Optional[str]]]) -> None:
    import csv

    fieldnames = [
        "file",
        "issuer_name",
        "card_last4",
        "billing_cycle_start",
        "billing_cycle_end",
        "payment_due_date",
        "statement_balance",
        "error",
    ]
    normalized: List[Dict[str, Optional[str]]] = []
    for r in rows:
        row: Dict[str, Optional[str]] = {k: r.get(k) for k in fieldnames}
        normalized.append(row)

    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(normalized)


def _write_transactions_csv(path: Path, rows: List[Dict[str, Optional[str]]]) -> None:
    """Write transactions to CSV with all dynamically detected columns."""
    import csv

    if not rows:
        return
    
    # Collect all unique column names across all rows
    all_columns = set()
    for row in rows:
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
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        
        # Ensure all rows have all fields (fill missing with empty string)
        for row in rows:
            complete_row = {col: row.get(col, "") for col in fieldnames}
            writer.writerow(complete_row)


if __name__ == "__main__":
    try:
        cli()
    except KeyboardInterrupt:
        sys.exit(130)