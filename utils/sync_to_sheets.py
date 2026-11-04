import gspread
from gspread.exceptions import SpreadsheetNotFound, APIError
from supabase import create_client, Client
import streamlit as st


def _col(n: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _normalize_rows(data: list[dict]) -> list[list[str]]:
    """Convert a list of dict records to a 2D matrix (header + rows) of strings."""
    if not data:
        return []

    columns: list[str] = []
    for row in data:
        for key in row.keys():
            if key not in columns:
                columns.append(key)

    values: list[list[str]] = [columns]
    for row in data:
        values.append([
            "" if row.get(col) is None else str(row.get(col))
            for col in columns
        ])
    return values


# Columns never copied into the backup sheet (secrets).
_SECRET_COLUMNS = {"smtp_password"}


def _read_all(supabase, table_name: str) -> list[dict]:
    """Every row: PostgREST returns at most 1000 rows per request, so a plain
    select("*") silently truncated tasks, subtasks and comments."""
    out, start = [], 0
    while True:
        chunk = (supabase.table(table_name).select("*")
                 .range(start, start + 999).execute().data or [])
        out += chunk
        if len(chunk) < 1000:
            break
        start += 1000
    return [{k: v for k, v in r.items() if k not in _SECRET_COLUMNS} for r in out]


def backup_supabase_to_sheets():
    """
    Scarica i dati da Supabase e li sincronizza in un Google Sheet.
    """
    try:
        # 1. Connessione a Supabase con la secret key (bypassa RLS)
        supabase_url = st.secrets["SUPABASE_URL"]
        supabase_key = st.secrets["SUPABASE_SECRET_KEY"]
        supabase: Client = create_client(supabase_url, supabase_key)

        # 2. Connessione a Google Sheets tramite service account
        gcp_sa = st.secrets["gcp_service_account"]
        required = [
            "type", "project_id", "private_key_id", "private_key",
            "client_email", "client_id", "auth_uri", "token_uri",
            "auth_provider_x509_cert_url", "client_x509_cert_url",
        ]
        missing = [k for k in required if not gcp_sa.get(k)]
        if missing:
            raise ValueError(
                f"Chiavi mancanti in gcp_service_account: {', '.join(missing)}"
            )

        google_creds = {k: gcp_sa[k] for k in required}

        try:
            gc = gspread.service_account_from_dict(google_creds)
        except Exception as e:
            return False, (
                f"Errore autenticazione service account ({type(e).__name__}): {e}. "
                "Controlla private_key e formato sezione [gcp_service_account]."
            )

        sheet_id = st.secrets.get("GOOGLE_SHEET_BACKUP_ID", "").strip()
        if not sheet_id:
            raise ValueError(
                "GOOGLE_SHEET_BACKUP_ID mancante in .streamlit/secrets.toml"
            )

        try:
            spreadsheet = gc.open_by_key(sheet_id)
        except SpreadsheetNotFound:
            sa_email = google_creds.get("client_email", "service account")
            return False, (
                f"Google Sheet non trovato o non condiviso. "
                f"Condividi il file con: {sa_email} (permesso Editor)."
            )
        except APIError as e:
            return False, (
                f"Errore API Google ({type(e).__name__}): {e}. "
                "Verifica che Google Sheets API e Google Drive API siano "
                "abilitate nel progetto GCP."
            )
        except Exception as e:
            return False, f"Errore apertura Google Sheet ({type(e).__name__}): {e}"

        # 3. Tabelle da esportare
        tables_to_sync = [
            "users",
            "projects",
            "deliverables",
            "tasks",
            "subtasks",
            "labels",
            "task_labels",
            "task_dependencies",
            "comments",
            "settings",
            # added with the features that came later
            "status_history",
            "conferences",
            "contracts",
            "project_activities",
            "timesheets",
            "deliverable_drafts",
            "login_events",
            "gantt_items",
            "proposals",
            "effort_plan",
        ]
        optional = set(tables_to_sync[10:])   # may not exist before their migration

        synced = []
        for table_name in tables_to_sync:

            # Leggi da Supabase
            try:
                data = _read_all(supabase, table_name)
            except Exception as e:
                if table_name in optional:
                    synced.append(f"{table_name} (assente, saltata)")
                    continue
                return False, (
                    f"Errore lettura tabella '{table_name}' "
                    f"({type(e).__name__}): {e}"
                )

            matrix = _normalize_rows(data)
            row_count = max(len(matrix) - 1, 0)

            # Trova o crea il foglio corrispondente
            try:
                worksheet = spreadsheet.worksheet(table_name)
            except gspread.exceptions.WorksheetNotFound:
                worksheet = spreadsheet.add_worksheet(
                    title=table_name,
                    rows=str(max(row_count + 20, 100)),
                    cols="30",
                )

            # Write first, then clear only what lies beyond the new data: with
            # clear() first, a failed update left the backup sheet empty.
            if matrix:
                n_rows, n_cols = len(matrix), max(len(r) for r in matrix)
                if worksheet.row_count < n_rows or worksheet.col_count < n_cols:
                    worksheet.resize(rows=max(worksheet.row_count, n_rows),
                                     cols=max(worksheet.col_count, n_cols))
                worksheet.update(range_name="A1", values=matrix)
                if worksheet.row_count > n_rows:
                    worksheet.batch_clear([f"A{n_rows + 1}:{_col(worksheet.col_count)}"
                                           f"{worksheet.row_count}"])
                if worksheet.col_count > n_cols:
                    worksheet.batch_clear([f"{_col(n_cols + 1)}1:{_col(worksheet.col_count)}"
                                           f"{n_rows}"])
            else:
                worksheet.clear()

            synced.append(f"{table_name} ({row_count} righe)")

        return True, "Backup completato: " + ", ".join(synced)

    except Exception as e:
        return False, f"Errore durante il backup ({type(e).__name__}): {e}"


if __name__ == "__main__":
    success, msg = backup_supabase_to_sheets()
    print(msg)