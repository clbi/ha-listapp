# Listapp för Home Assistant

[![Validera](https://github.com/clbi/ha-listapp/actions/workflows/validate.yml/badge.svg)](https://github.com/clbi/ha-listapp/actions/workflows/validate.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)

Visa och jobba med dina handlingslistor och att göra-listor från
[Listapp](https://listapp-black.vercel.app/) i Home Assistant. Önskelistor visas
aldrig, så du ser inte vad andra har bockat av.

## Installation

### HACS (anpassat repo)

1. HACS → ⋮ → **Custom repositories** → lägg till `https://github.com/clbi/ha-listapp`
   som typen **Integration**.
2. Installera **Listapp** och starta om Home Assistant.

### Manuellt

Kopiera `custom_components/listapp` till `config/custom_components/` och starta om.

## Kom igång

1. **Inställningar → Enheter och tjänster → Lägg till integration → Listapp**.
2. Ange e-post och lösenord som du använder i Listapp. Har du inget lösenord kan du
   lämna fältet tomt, då får du en sexsiffrig kod via e-post i stället.
3. Välj vilka handlingslistor och att göra-listor som ska synas.

Du kan byta listor senare under integrationens **Konfigurera**.

## Vad du får

Varje vald lista blir en att göra-lista (`todo.*`) som syns under
**Att göra** i sidomenyn och fungerar med HA:s inbyggda att göra-kort och
tjänsterna `todo.add_item`, `todo.update_item`, `todo.remove_item` och
`todo.remove_completed_items`.

- Lägg till, byt namn, skriv en anteckning, bocka av och ta bort varor.
- Dra varor i en annan ordning; ordningen är densamma som i appen.
- Ändringar du gör i HA skickas direkt. Ändringar från appen syns i HA inom 30 sekunder.
- Tas listan bort i appen, eller lämnar du den, blir entiteten otillgänglig.
- Entiteten har attributet `list_kind` (`shopping` eller `todo`). I att göra-listor
  finns även `assignees`, med namnet på den som varje tilldelad uppgift är given
  till. Kortet visar namnet under uppgiften. Tilldelning görs i appen.

## Dashboardkort

Integrationen har ett eget kort som laddas automatiskt, du behöver inte lägga
till någon resurs. Välj **Listapp** i kortväljaren, eller skriv:

```yaml
type: custom:listapp-card
title: Handla
```

Kortet visar alla dina Listapp-listor med flikar för att byta lista, ett fält för
att lägga till varor eller uppgifter, avbockning med ett tryck och en knapp som tar bort allt
avbockat.

| Inställning | Standard | Vad den gör |
| --- | --- | --- |
| `title` | ingen | Rubrik överst i kortet |
| `entities` | alla Listapp-listor | Vilka listor som ska visas, t.ex. `[todo.listapp_coop]` |
| `show_completed` | `true` | Visa avbockade varor |

Ser du inte kortet direkt efter installationen, ladda om sidan i webbläsaren.

## Hur det fungerar

Integrationen loggar in via Listapps egen inloggning och läser och ändrar listorna
som den inloggade användaren, så samma regler gäller som i appen: du ser bara listor
du äger eller är medlem i. Home Assistant sparar bara en refresh-token, aldrig ditt
lösenord.

Från version 0.3 loggar integrationen in via appen i stället för direkt mot
Supabase. Har du en äldre version inloggad flyttas inloggningen över automatiskt
när du uppdaterar, så du behöver inte logga in igen. Uppdatera innan Listapp
lämnar Supabase helt; annars får du logga in en gång till.

Byter du lösenord i appen loggas alla andra inloggningar ut, även Home Assistant.
Då ber Home Assistant dig logga in igen (under **Inställningar**): ange det nya
lösenordet, eller lämna fältet tomt för att få en kod via e-post.

## Utveckling

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

GitHub Actions kör testerna, hassfest och HACS-valideringen vid varje push och
pull request.

## Släppa en ny version

1. Höj `version` i `custom_components/listapp/manifest.json` (och `VERSION` i
   `frontend/listapp-card.js`).
2. Skapa en release på GitHub med taggen `vX.Y.Z`. HACS visar den som en
   uppdatering.

## Licens

MIT
