r"""Настройки шести веб-ИИ. Вёрстка сайтов меняется, поэтому селекторы можно переопределить без пересборки:
положите %LOCALAPPDATA%\LocalAgent\sites.json вида {"claude": {"input": ["..."], "answer": ["..."]}}.
Если ни один селектор ответа не сработал, браузерный модуль берёт ответ как «новый текст на странице»."""
import os, json
import paths

SITES = {
    "chatgpt": {
        "name": "ChatGPT", "url": "https://chatgpt.com/",
        "input": ["#prompt-textarea", "div[contenteditable='true']", "textarea"],
        "answer": ["div[data-message-author-role='assistant']"],
        "stop": ["button[data-testid='stop-button']", "button[aria-label='Stop streaming']"],
        "login": ["button[data-testid='login-button']", "a[href*='/auth/login']"],
        "limit_markers": ["you've reached", "usage limit", "достигли лимита"],
    },
    "claude": {
        "name": "Claude", "url": "https://claude.ai/new",
        "input": ["div[contenteditable='true'].ProseMirror", "div[contenteditable='true']"],
        "answer": [".font-claude-response", "div[data-is-streaming]"],
        "stop": ["button[aria-label='Stop response']", "button[aria-label='Stop Response']"],
        "login": ["a[href*='/login']", "button:has-text('Continue with Google')"],
        "limit_markers": ["usage limit", "reached your limit", "message limit", "достигли лимита"],
    },
    "gemini": {
        "name": "Gemini", "url": "https://gemini.google.com/app",
        "input": ["rich-textarea div[contenteditable='true']", ".ql-editor", "div[contenteditable='true']"],
        "answer": ["message-content", ".model-response-text", "div.markdown"],
        "stop": ["button[aria-label='Stop response']", "button.stop"],
        "login": ["a[href*='accounts.google.com/ServiceLogin']", "a[href*='accounts.google.com']"],
        "limit_markers": ["reached your limit", "usage limit", "достигли лимита"],
    },
    "grok": {
        "name": "Grok", "url": "https://grok.com/",
        "input": ["textarea", "div[contenteditable='true']"],
        "answer": [".response-content-markdown", "div.message-bubble"],
        "stop": ["button[aria-label='Stop model response']", "button[aria-label='Stop']"],
        "login": ["a[href*='sign-in']", "button:has-text('Sign in')"],
        "limit_markers": ["rate limit", "reached your limit", "достигли лимита"],
    },
    "perplexity": {
        "name": "Perplexity", "url": "https://www.perplexity.ai/",
        "input": ["#ask-input", "div[contenteditable='true']", "textarea"],
        "answer": ["div[id^='markdown-content']", ".prose"],
        "stop": ["button[aria-label='Stop']"],
        "login": ["button:has-text('Sign in')", "button:has-text('Log in')"],
        "limit_markers": ["reached your limit", "daily limit", "достигли лимита"],
    },
    "deepseek": {
        "name": "DeepSeek", "url": "https://chat.deepseek.com/",
        "input": ["textarea#chat-input", "textarea"],
        "answer": [".ds-markdown"],
        "stop": [],
        "login": ["a[href*='sign_in']", "button:has-text('Log in')"],
        "limit_markers": ["server is busy", "usage limit", "достигли лимита"],
    },
}


def load_sites():
    sites = {k: dict(v) for k, v in SITES.items()}
    try:
        if os.path.exists(paths.SITES_OVERRIDE):
            with open(paths.SITES_OVERRIDE, encoding="utf8") as f:
                for k, v in json.load(f).items():
                    sites.setdefault(k, {"name": k, "url": "", "input": [], "answer": [], "stop": [], "login": [],
                                         "limit_markers": []}).update(v)
    except Exception as e:
        paths.log(f"sites.json: {e}")
    return sites
