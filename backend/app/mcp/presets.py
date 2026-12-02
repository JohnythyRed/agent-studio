"""A few well-known MCP servers to start from. Paths and tokens are placeholders to fill in."""

PRESETS = [
    {
        "id": "filesystem",
        "name": "filesystem",
        "label": "Filesystem",
        "description": {
            "cs": "Čtení a zápis souborů v zadaných složkách (poslední argument = povolená složka).",
            "en": "Read and write files in the given folders (last argument = allowed folder).",
        },
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "/data/files"],
    },
    {
        "id": "fetch",
        "name": "fetch",
        "label": "Fetch",
        "description": {
            "cs": "Stažení webové stránky a převod na Markdown.",
            "en": "Download a web page and convert it to Markdown.",
        },
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
    },
    {
        "id": "time",
        "name": "time",
        "label": "Time",
        "description": {"cs": "Aktuální čas a převody časových pásem.", "en": "Current time and time zone conversion."},
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-time", "--local-timezone=Europe/Prague"],
    },
    {
        "id": "git",
        "name": "git",
        "label": "Git",
        "description": {
            "cs": "Práce s lokálním git repozitářem (stav, diff, log, commit…).",
            "en": "Work with a local git repository (status, diff, log, commit…).",
        },
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-git", "--repository", "/data/repo"],
    },
    {
        "id": "sequential-thinking",
        "name": "thinking",
        "label": "Sequential thinking",
        "description": {
            "cs": "Nástroj pro postupné, strukturované promýšlení složitých problémů.",
            "en": "A tool for step-by-step, structured reasoning about hard problems.",
        },
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
    },
    {
        "id": "playwright",
        "name": "browser",
        "label": "Playwright (browser)",
        "description": {
            "cs": "Ovládání webového prohlížeče – navigace, klikání, vyplňování formulářů.",
            "en": "Drive a web browser – navigate, click, fill in forms.",
        },
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp@latest", "--headless"],
    },
    {
        "id": "github",
        "name": "github",
        "label": "GitHub (remote)",
        "description": {
            "cs": "Repozitáře, issues a pull requesty. Do hlavičky Authorization vlož osobní token (PAT).",
            "en": "Repositories, issues and pull requests. Put a personal access token in the Authorization header.",
        },
        "transport": "http",
        "url": "https://api.githubcopilot.com/mcp/",
        "headers": {"Authorization": "Bearer "},
    },
]
