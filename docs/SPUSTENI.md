# Jak spustit Agent Studio na notebooku

Návod je pro **Windows**. Na macOS a Linuxu je postup stejný, liší se jen instalace programů v kroku 1.

## 1. Nainstaluj dva programy (jen poprvé)

1. **Git**: <https://git-scm.com/download/win>. Instalaci odklikej s výchozím nastavením.
2. **Docker Desktop**: <https://www.docker.com/products/docker-desktop/>
   - Pokud se během instalace zeptá na **WSL 2**, potvrď to a restartuj počítač.
   - Po restartu Docker Desktop spusť a počkej, až vlevo dole svítí zeleně **Engine running**.

## 2. Stáhni projekt (jen poprvé)

Otevři **PowerShell** (Start → napiš „PowerShell“) a zadej:

```powershell
cd ~\Documents
git clone https://github.com/JohnythyRed/agent-studio.git
cd agent-studio
```

Repozitář je soukromý, takže se otevře okno s **přihlášením ke GitHubu**. Přihlas se svým účtem.

## 3. Spusť aplikaci

Ve složce `agent-studio` zadej:

```powershell
docker compose up -d --build
```

- Poprvé to trvá **5–10 minut**, protože se stahuje a sestavuje vše potřebné. Další spuštění trvají pár sekund.
- Až příkaz doběhne, otevři v prohlížeči **<http://localhost:8000>**.

## 4. První kroky v aplikaci

1. **Nastav heslo.** Chrání aplikaci a budeš ho zadávat při přihlášení.
2. **Rooms → Vytvořit demo tým** a napiš libovolný úkol. Demo běží zdarma bez API klíče, takže si
   prohlédneš, jak agenti spolupracují.
3. **API klíče → Přidat klíč.** Globální klíč platí pro všechny roomy. Klíč jen pro jeden room
   přidáš v nastavení roomu a smaže se spolu s ním. Kde klíče získat:
   - Claude: <https://console.anthropic.com> → Settings → API Keys (je potřeba dobít kredit)
   - OpenAI: <https://platform.openai.com/api-keys>
   - Gemini: <https://aistudio.google.com/apikey>

   Po vložení klikni na **Otestovat**.
4. **Tým**: v roomu klikni na **Tým**. Uprav manažera (poskytovatel *Anthropic*, model `claude-opus-5-5`)
   a přidej další agenty, prázdné nebo **Ze šablony**. Pokud už máš uložený API klíč, nový room i noví
   agenti rovnou dostanou model daného poskytovatele.
5. **Nastavení → Limity**: nastav si maximální útratu. Výchozí je 2 $ za běh a 50 $ měsíčně.

## Každodenní používání

| Co chceš | Co udělat |
|---|---|
| Spustit | Zapni **Docker Desktop**, aplikace se spustí sama. Pak otevři <http://localhost:8000>. |
| Vypnout | V PowerShellu ve složce `agent-studio`: `docker compose down` |
| Aktualizovat na novou verzi | `git pull` a potom `docker compose up -d --build` |
| Podívat se, co se děje (log) | `docker compose logs -f` (ukončíš klávesami Ctrl+C) |

Do PowerShellu se do složky projektu vždycky dostaneš příkazem `cd ~\Documents\agent-studio`.

## Zálohy – důležité

Všechna data jsou ve složce **`agent-studio\data`**: agenti, roomy, konverzace, znalostní báze
i šifrované API klíče.

- Zálohuj **celou** složku `data`.
- Nejdůležitější je soubor **`data\secret.key`**. Bez něj uložené API klíče a tokeny nepůjdou přečíst.
- Složku `data` nikomu neposílej a nedávej ji do gitu. Git ji ignoruje sám.

## Když něco nejde

| Problém | Řešení |
|---|---|
| `docker` není rozpoznán jako příkaz | Docker Desktop neběží nebo je potřeba po instalaci restartovat počítač. |
| Stránka localhost:8000 se nenačte | Počkej chvilku po startu, pak zkontroluj `docker compose logs -f`. |
| Port 8000 je obsazený | V `docker-compose.yml` změň `127.0.0.1:8000:8000` na `127.0.0.1:8080:8000` a otevři <http://localhost:8080>. |
| Lokální modely přes Ollamu | Jako Base URL zadej `http://host.docker.internal:11434/v1`, ne `localhost`. |
| MCP server nebo nástroj nevidí moje soubory | Aplikace běží v kontejneru. Složku z notebooku připoj v `docker-compose.yml` pod `volumes:` řádkem `- C:/Users/<jmeno>/Dokumenty/projekt:/data/files` a v aplikaci pak používej cestu `/data/files`. |

## Bez Dockeru (pro pokročilé)

Potřebuješ **Python 3.12+** (<https://www.python.org/downloads/>, při instalaci zaškrtni *Add to PATH*)
a **Node.js 20+** (<https://nodejs.org>). Pak ve složce projektu spusť:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

Aplikace poběží na <http://127.0.0.1:8000>, dokud okno PowerShellu nezavřeš. MCP servery v tomhle
režimu poběží přímo na notebooku, takže pro ně musí být nainstalované `npx` (je součástí Node.js)
nebo `uvx`.
