# J.A.R.V.I.S. Cloud

Assistente personale di produttività in italiano basato su **FastAPI**, **Google Gemini** (`google-genai`), integrazione opzionale **Google Calendar / Gmail** (OAuth 2.0) e interfaccia web o desktop nativa (`pywebview`).

## Descrizione e architettura

J.A.R.V.I.S. combina la flessibilità di un modello LLM cloud con un modello di sicurezza *human-in-the-loop*:

- **Backend API (`app/main.py`)**: espone gli endpoint `/api/health`, `/api/models`, `/api/models/selected`, `/api/chat`, `/api/actions`, `/api/actions/{id}/confirm` e `/api/actions/{id}/cancel`, oltre a servire l'interfaccia statica (`static/index.html`).
- **Orchestratore (`app/agent.py`)**:
  - Collega **Gemini** tramite l'SDK ufficiale `google-genai` (con cache del client per `api_key`, retry automatico su errori transitori `503`/`429`/timeout e modello configurabile via `GEMINI_MODEL`).
  - Include un **fast-path locale** per i comandi semplici di sola lettura e aiuto (`Che impegni ho`, `Riassumi le email`, `Mostra le note`, `Mostra i promemoria`, `ciao`, `aiuto`), evitando chiamate di rete non necessarie.
  - Se `GEMINI_API_KEY` manca o l'LLM non è raggiungibile, ripiega automaticamente sul parser locale italiano (`local`).
  - Dall'interfaccia si può scegliere il modello: parser locale, modelli Ollama/compatibili in esecuzione su localhost, oppure modelli cloud Gemini/OpenAI/Anthropic se la relativa chiave è presente.
- **Strumenti (`app/tools.py`)**:
  - **Sicuri (esecuzione automatica)**: `list_calendar_events`, `summarize_unread_emails`, `create_email_draft`, `save_note`, `list_notes`, `add_reminder`, `list_reminders`.
  - **Sensibili (conferma obbligatoria)**: `send_email` e `delete_file` non vengono **mai** eseguiti automaticamente dal modello; vengono sempre messi in coda in `pending_actions`. Solo dopo conferma manuale (`POST /api/actions/{id}/confirm`), `send_email` invia realmente tramite Gmail API (se configurato) mentre `delete_file` resta simulato.
  - Con `credentials.json` assente, Calendar e Gmail usano automaticamente dati mock senza mandare in crash l'app.
- **Persistenza (`app/storage.py`)**: database locale SQLite in `data/jarvis.db` per note, promemoria, bozze locali e coda `pending_actions`.
- **Launcher desktop (`desktop.py`, `app/paths.py`, `JARVIS.spec`)**: avvia `uvicorn` in background e apre una finestra nativa con `pywebview`, compilabile in eseguibile Windows `--onedir --noconsole` tramite PyInstaller.

## Requisiti di sistema

- **Python**: 3.11+ (testato con Python 3.15 su Windows 11)
- **Sistema operativo**: Windows (supporto desktop nativo con `pywebview` e `avvia_jarvis.bat`); backend FastAPI compatibile anche con altri OS
- **Dipendenze principali** (`requirements.txt`):
  - `fastapi`, `uvicorn`, `python-dotenv`
  - `google-genai`
  - `google-api-python-client`, `google-auth-oauthlib`, `google-auth-httplib2`, `httplib2`
  - *(opzionali per build desktop)* `pywebview`, `pyinstaller`

## Installazione e configurazione

1. **Clona il repository**:
   ```bash
   git clone https://github.com/GAZucchini/jarvis-cloud.git
   cd jarvis-cloud
   ```

2. **Crea e attiva un ambiente virtuale**:
   ```powershell
   python -m venv venv
   venv\Scripts\activate
   ```

3. **Installa le dipendenze**:
   ```powershell
   pip install -r requirements.txt
   ```

4. **Configura le variabili d'ambiente**:
   Copia `.env.example` in `.env` e inserisci la tua chiave API:
   ```powershell
   copy .env.example .env
   ```
   Apri `.env` e compila almeno:
   - `GEMINI_API_KEY`: la tua chiave Google Gemini
   - `GEMINI_MODEL`: modello desiderato (opzionale; default `gemini-helium`)

5. **(Opzionale) Configura Google Calendar e Gmail (OAuth 2.0)**:
   - Scarica le credenziali OAuth 2.0 desktop da Google Cloud Console e salvale nella root del progetto come `credentials.json`.
   - Al primo utilizzo di Calendar o Gmail si aprirà il browser per il consenso e verrà generato `token.json`.
   - Senza `credentials.json`, l'app continua a funzionare con dati mock.
   - Con `credentials.json` presente, un errore di Calendar o Gmail viene mostrato all'utente e non viene sostituito da dati mock.

> **Sicurezza:** `.env`, `credentials.json`, `token.json` e `data/jarvis.db` sono esclusi tramite `.gitignore` e non devono mai essere committati.

## Avvio e utilizzo

### Modalità web locale
Con `uvicorn`:
```powershell
uvicorn app.main:app --reload
```
Oppure su Windows con doppio clic su `avvia_jarvis.bat`. L'interfaccia è disponibile su `http://127.0.0.1:8000`. Dal menu **Modello** puoi passare dal parser locale ai modelli cloud o a un server locale come Ollama.

### Modalità desktop nativa
Installa le dipendenze desktop (se non presenti):
```powershell
pip install pywebview pyinstaller
```
Avvia la finestra nativa:
```powershell
python desktop.py
```

### Compilazione eseguibile Windows (`.exe`)
```powershell
pyinstaller --clean --noconfirm JARVIS.spec
```
L'eseguibile viene generato in `dist\JARVIS\JARVIS.exe` (senza includere segreti né database). Per usarlo con i tuoi dati reali, copia manualmente in `dist\JARVIS\`: `.env`, `credentials.json`, `token.json` e `data\jarvis.db`.

## Esempi di comandi

- `Che impegni ho`
- `Riassumi le email`
- `Mostra le note` / `Crea una nota titolo: Spesa contenuto: Comprare il latte`
- `Mostra i promemoria` / `Ricordami di chiamare Marco domani`
- `Scrivi una bozza a mario@example.com per spostare la riunione`
- `Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani` *(richiede conferma; con Gmail configurato l'invio è reale)*
- `Elimina il file report.pdf` *(richiede conferma, esecuzione sempre simulata)*

## Test

```powershell
pip install -r requirements-dev.txt
pytest
```

## Licenza

Questo progetto è distribuito sotto **licenza proprietaria** (*All Rights Reserved* / *Tutti i diritti riservati*). Vedi il file [LICENSE](./LICENSE) per i dettagli completi. Qualsiasi copia, modifica, distribuzione o uso non autorizzato senza permesso scritto esplicito dell'autore è vietato.
