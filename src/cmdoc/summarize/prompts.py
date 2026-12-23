"""What the local model is asked (Italian). Every item must carry a verbatim quote and its page."""

from __future__ import annotations

from .sections import BY_KEY

SYSTEM = """Sei un sistema che estrae dati clinici da documenti sanitari italiani (referti, lettere di dimissione, visite specialistiche) per compilare un Patient Summary.

REGOLE OBBLIGATORIE
1. Estrai SOLO ciò che è scritto nel documento. Non dedurre, non completare, non usare conoscenze esterne.
2. "citazione": copia parola per parola un tratto CONTIGUO del documento che sostiene la voce (stessa grafia, massimo 30 parole, senza puntini di sospensione). "pagina": il numero N dell'intestazione === PAGINA N === in cui si trova.
3. "testo": la voce in forma breve, con le parole del documento.
4. Se il documento afferma esplicitamente un'assenza (es. «nega allergie», «allergie: nessuna», «non fumatore»), crea la voce con "negato": true.
5. "data": solo se è scritta nella citazione, come nel documento; altrimenti "".
6. Ignora intestazioni, dati anagrafici, firme e informazioni amministrative.
7. I segnaposto tra parentesi quadre (es. [PAZIENTE_1]) sostituiscono dati personali: lasciali come sono.
8. Se per una sezione non c'è nulla, restituisci una lista vuota. Una lista vuota è meglio di una voce inventata."""


def _item_schema() -> dict:
    s = {"type": "string"}
    return {
        "type": "object",
        "properties": {"testo": s, "citazione": s, "pagina": {"type": "integer"}, "data": s,
                       "negato": {"type": "boolean"}, "stato": s, "dose": s, "frequenza": s},
        "required": ["testo", "citazione", "pagina", "negato"],
    }


def schema_for(keys: list[str]) -> dict:
    item = _item_schema()
    return {"type": "object", "properties": {k: {"type": "array", "items": item} for k in keys}, "required": keys}


def user_prompt(keys: list[str], title: str | None, date: str | None, text: str) -> str:
    wanted = "\n".join(f'- "{k}": {BY_KEY[k].ai_help}' for k in keys)
    extra = ('\nPer "terapie" compila anche "dose" e "frequenza" se scritte. '
             'Per "problemi" compila "stato" (attivo, pregresso) solo se scritto.') if {"terapie", "problemi"} & set(keys) else ""
    return (f"SEZIONI DA COMPILARE\n{wanted}{extra}\n\n"
            f"DOCUMENTO (tipo: {title or 'non indicato'}; data: {date or 'non indicata'})\n{text}")
