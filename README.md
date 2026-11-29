# Listapp för Home Assistant

Visa och jobba med dina handlingslistor från [Listapp](https://github.com/clbi/Listapp)
i Home Assistant.

> Under utveckling. Inloggning och handlingslistor som att göra-listor finns på
> plats; ett eget dashboardkort kommer i nästa steg.

## Installation

### HACS (anpassat repo)

1. HACS → ⋮ → **Custom repositories** → lägg till `https://github.com/clbi/ha-listapp`
   som typen **Integration**.
2. Installera **Listapp** och starta om Home Assistant.

### Manuellt

Kopiera `custom_components/listapp` till `config/custom_components/` och starta om.

## Kom igång

1. **Inställningar → Enheter och tjänster → Lägg till integration → Listapp**.
2. Ange e-postadressen du använder i Listapp. Du får en sexsiffrig kod via e-post.
3. Skriv in koden och välj vilka handlingslistor som ska synas.

Du kan byta listor senare under integrationens **Konfigurera**.

## Vad du får

Varje vald handlingslista blir en att göra-lista (`todo.*`) som syns under
**Att göra** i sidomenyn och fungerar med HA:s inbyggda att göra-kort och
tjänsterna `todo.add_item`, `todo.update_item`, `todo.remove_item` och
`todo.remove_completed_items`.

- Lägg till, byt namn, skriv en anteckning, bocka av och ta bort varor.
- Dra varor i en annan ordning; ordningen är densamma som i appen.
- Ändringar du gör i HA skickas direkt. Ändringar från appen syns i HA inom 30 sekunder.
- Tas listan bort i appen, eller lämnar du den, blir entiteten otillgänglig.

## Hur det fungerar

Integrationen pratar direkt med Listapps Supabase-backend som den inloggade
användaren, så samma regler gäller som i appen: du ser bara listor du äger eller är
medlem i. Home Assistant sparar bara en refresh-token, aldrig något lösenord.
Går inloggningen ut ber Home Assistant dig logga in igen med en ny kod.

## Utveckling

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```
