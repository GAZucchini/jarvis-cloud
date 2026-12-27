# Token UI e gap Figma

Nessun file Figma è collegato al repository `jarvis-cloud`. Il connettore Figma è autenticato, ma non esiste un file, una library o un frame dell'agente da cui estrarre token. Il seat Figma disponibile è in sola lettura.

## Cosa manca in Figma

- File design system con variabili colore, tipografia, spacing, radius, bordi, elevazioni
- Frame: shell a pannelli, thread, messaggio utente/assistente, composer, tool-call, pending action, empty/error, light/dark, mobile
- Componenti riutilizzabili allineati a `static/tokens.css`

## Token proposti (già implementati in CSS)

| Ruolo | Dark | Light |
| --- | --- | --- |
| Sfondo | `#000000` | `#f7f7f8` |
| Superficie | `#0a0a0a` | `#ffffff` |
| Pannello | `#141414` | `#f0f0f2` |
| Bordo | `#2a2a2a` | `#d4d4d8` |
| Testo | `#f5f5f5` | `#18181b` |
| Muto | `#a3a3a3` | `#52525b` |
| Accento | `#ffffff` | `#18181b` |
| Successo / errore | `#86efac` / `#fca5a5` | `#15803d` / `#b91c1c` |

Spacing: 4 / 8 / 12 / 16 / 24 / 32. Radius: 10 / 14 / 20. Larghezza lettura: 760px.

Il tema scuro è il predefinito. Il selettore modelli in UI nasconde il parser interno.

Quando esisterà un file Figma, importare questi token come variabili con modi Dark/Light e allineare i frame dell'agente prima di ulteriori restyling.
