# Token UI e gap Figma

Nessun file Figma è collegato al repository `jarvis-cloud`. Il connettore Figma è autenticato, ma non esiste un file, una library o un frame dell'agente da cui estrarre token. Il seat Figma disponibile è in sola lettura.

## Cosa manca in Figma

- File design system con variabili colore, tipografia, spacing, radius, bordi, elevazioni
- Frame: shell a pannelli, thread, messaggio utente/assistente, composer, tool-call, pending action, empty/error, light/dark, mobile
- Componenti riutilizzabili allineati a `static/tokens.css`

## Token proposti (già implementati in CSS)

| Ruolo | Dark | Light |
| --- | --- | --- |
| Sfondo | `#0c1016` | `#f3f5f8` |
| Superficie | `#121821` | `#ffffff` |
| Pannello | `#171e28` | `#e9eef4` |
| Bordo | `#2c3a4a` | `#cfd8e3` |
| Testo | `#e8eef6` | `#15202b` |
| Muto | `#93a3b5` | `#5b6b7c` |
| Accento | `#e0b15a` | `#9a6d1f` |
| Successo / errore | `#8fce9a` / `#e08b8b` | `#1f7a45` / `#b42318` |

Spacing: 4 / 8 / 12 / 16 / 24 / 32. Radius: 8 / 12 / 16. Larghezza lettura: 760px.

Quando esisterà un file Figma, importare questi token come variabili con modi Dark/Light e allineare i frame dell'agente prima di ulteriori restyling.
