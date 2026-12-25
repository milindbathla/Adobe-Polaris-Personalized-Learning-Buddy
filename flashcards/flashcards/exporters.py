from __future__ import annotations

import html
import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import FlashcardDeck


_MONEY_JS = r"""    // The math renderer ignores "\$" and treats any two "$" as math, so "$100 and $200"
    // would be garbled. Each "$" that is money gets its own element, which it skips.
    const DOLLARS = /(\\\$)|(\$\$[\s\S]+?\$\$|\$(?!\s)(?:\\[\s\S]|[^$\\\n])*?(?:\\[\s\S]|[^$\\\s])\$(?!\d))|(\$)/g;

    function splitMoney(value) {
      const text = String(value ?? '');
      const parts = [];
      let plain = '';
      let end = 0;
      for (const match of text.matchAll(DOLLARS)) {
        plain += text.slice(end, match.index);
        end = match.index + match[0].length;
        if (match[2]) {
          plain += match[2];
        } else {
          parts.push({ text: plain, money: false }, { text: '$', money: true });
          plain = '';
        }
      }
      parts.push({ text: plain + text.slice(end), money: false });
      return parts.filter(part => part.text);
    }

    function setMathText(element, value) {
      element.replaceChildren(...splitMoney(value).map(part => {
        if (!part.money) return document.createTextNode(part.text);
        const span = document.createElement('span');
        span.className = 'money';
        span.textContent = part.text;
        return span;
      }));
    }
"""


def export_deck_to_html(deck: FlashcardDeck, target: str | Path | None = None) -> str:
    """Generate a self-contained, offline interactive HTML card study viewer."""
    # Escaping "<" stops card text such as "</script>" from breaking out of the script tag.
    cards_json = json.dumps([c.to_dict() for c in deck.cards], ensure_ascii=False).replace("<", "\\u003c")
    money_js = _MONEY_JS
    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Flashcards ({len(deck.cards)} cards)</title>
  <!-- Math rendering needs a connection; offline, formulas show as LaTeX source. -->
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js" onload="typeset()"></script>
  <style>
    :root {{
      --bg: #0f172a;
      --card-bg: #1e293b;
      --text: #f8fafc;
      --text-muted: #94a3b8;
      --primary: #6366f1;
      --primary-hover: #4f46e5;
      --border: #334155;
      --easy: #10b981;
      --med: #f59e0b;
      --hard: #ef4444;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 2rem 1rem;
    }}
    .container {{ width: 100%; max-width: 720px; display: flex; flex-direction: column; gap: 1.5rem; }}
    header {{ text-align: center; }}
    h1 {{ font-size: 1.8rem; margin-bottom: 0.3rem; }}
    .stats {{ color: var(--text-muted); font-size: 0.9rem; }}
    .controls {{
      display: flex;
      gap: 0.75rem;
      flex-wrap: wrap;
      justify-content: center;
      align-items: center;
    }}
    button {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      color: var(--text);
      padding: 0.6rem 1.2rem;
      border-radius: 8px;
      font-weight: 500;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    button:hover {{ background: var(--primary); border-color: var(--primary); }}
    .card-scene {{
      width: 100%;
      height: 340px;
      perspective: 1200px;
      cursor: pointer;
    }}
    .flashcard {{
      width: 100%;
      height: 100%;
      position: relative;
      transform-style: preserve-3d;
      transition: transform 0.5s cubic-bezier(0.4, 0, 0.2, 1);
      border-radius: 16px;
      box-shadow: 0 10px 25px -5px rgba(0,0,0,0.5);
    }}
    .flashcard.flipped {{ transform: rotateY(180deg); }}
    .card-face {{
      position: absolute;
      inset: 0;
      backface-visibility: hidden;
      border-radius: 16px;
      border: 1px solid var(--border);
      background: var(--card-bg);
      padding: 2rem;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .card-back {{ transform: rotateY(180deg); background: #1a2234; }}
    .card-header {{ display: flex; justify-content: space-between; align-items: center; }}
    .badge {{
      font-size: 0.75rem;
      padding: 0.2rem 0.6rem;
      border-radius: 9999px;
      font-weight: 600;
      text-transform: uppercase;
    }}
    .badge-easy {{ background: rgba(16,185,129,0.2); color: var(--easy); }}
    .badge-medium {{ background: rgba(245,158,11,0.2); color: var(--med); }}
    .badge-hard {{ background: rgba(239,68,68,0.2); color: var(--hard); }}
    .topic {{ font-size: 0.85rem; color: var(--text-muted); }}
    .card-content {{
      margin: auto 0;
      font-size: 1.25rem;
      line-height: 1.6;
      word-break: break-word;
      white-space: pre-wrap;
    }}
    .card-footer {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.8rem;
      color: var(--text-muted);
    }}
    .hint {{ font-style: italic; opacity: 0.8; }}
    .progress-bar-container {{
      width: 100%;
      background: var(--border);
      height: 6px;
      border-radius: 3px;
      overflow: hidden;
    }}
    .card-face {{ overflow-y: auto; }}
    .progress-bar {{
      height: 100%;
      background: var(--primary);
      width: 0%;
      transition: width 0.3s ease;
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Flashcards Study Deck</h1>
      <div class="stats" id="stats-label">{len(deck.cards)} cards | Model: {html.escape(deck.model or 'N/A')}</div>
    </header>

    <div class="progress-bar-container">
      <div class="progress-bar" id="progress-bar"></div>
    </div>

    <div class="card-scene" onclick="toggleFlip()">
      <div class="flashcard" id="card">
        <div class="card-face card-front">
          <div class="card-header">
            <span class="topic" id="front-topic">Topic</span>
            <span class="badge" id="front-difficulty">medium</span>
          </div>
          <div class="card-content" id="front-question">Question</div>
          <div class="card-footer">
            <span id="front-source">Source</span>
            <span class="hint">Click or Space to flip</span>
          </div>
        </div>
        <div class="card-face card-back">
          <div class="card-header">
            <span class="topic" id="back-topic">Answer</span>
            <span class="badge" id="back-type">basic</span>
          </div>
          <div class="card-content" id="back-answer">Answer</div>
          <div class="card-footer">
            <span id="back-location">Location</span>
            <span class="hint">Click or Space to flip</span>
          </div>
        </div>
      </div>
    </div>

    <div class="controls">
      <button onclick="prevCard()">← Previous</button>
      <span id="card-index" style="min-width: 80px; text-align: center;">1 / {len(deck.cards)}</span>
      <button onclick="nextCard()">Next →</button>
      <button onclick="shuffleDeck()">🔀 Shuffle</button>
    </div>
  </div>

  <script>
    const cards = {cards_json};
    let currentIndex = 0;
    let isFlipped = false;

{money_js}
    function typeset() {{
      if (!window.renderMathInElement) return;
      ['front-question', 'back-answer'].forEach(id => renderMathInElement(document.getElementById(id), {{
        delimiters: [{{left: '$$', right: '$$', display: true}}, {{left: '$', right: '$', display: false}}],
        ignoredClasses: ['money'],
        throwOnError: false
      }}));
    }}

    function renderCard() {{
      if (!cards.length) return;
      const c = cards[currentIndex];
      isFlipped = false;
      document.getElementById('card').classList.remove('flipped');
      document.getElementById('front-topic').textContent = c.topic || 'General';
      setMathText(document.getElementById('front-question'), c.question);
      const diffEl = document.getElementById('front-difficulty');
      diffEl.textContent = c.difficulty || 'medium';
      diffEl.className = 'badge badge-' + (c.difficulty || 'medium');
      document.getElementById('front-source').textContent = c.source ? `${{c.source}}` : '';

      document.getElementById('back-topic').textContent = (c.topic ? c.topic + ' — ' : '') + 'Answer';
      setMathText(document.getElementById('back-answer'), Array.isArray(c.answer) ? c.answer.map(a => '• ' + a).join('\\n') : c.answer);
      document.getElementById('back-type').textContent = c.type || 'basic';
      document.getElementById('back-location').textContent = c.location ? `${{c.location}}` : '';

      document.getElementById('card-index').textContent = `${{currentIndex + 1}} / ${{cards.length}}`;
      document.getElementById('progress-bar').style.width = `${{((currentIndex + 1) / cards.length) * 100}}%`;
      typeset();
    }}

    function toggleFlip() {{
      isFlipped = !isFlipped;
      document.getElementById('card').classList.toggle('flipped', isFlipped);
    }}

    function nextCard() {{
      if (currentIndex < cards.length - 1) {{
        currentIndex++;
        renderCard();
      }}
    }}

    function prevCard() {{
      if (currentIndex > 0) {{
        currentIndex--;
        renderCard();
      }}
    }}

    function shuffleDeck() {{
      for (let i = cards.length - 1; i > 0; i--) {{
        const j = Math.floor(Math.random() * (i + 1));
        [cards[i], cards[j]] = [cards[j], cards[i]];
      }}
      currentIndex = 0;
      renderCard();
    }}

    document.addEventListener('keydown', (e) => {{
      if (e.code === 'Space') {{
        e.preventDefault();
        toggleFlip();
      }} else if (e.code === 'ArrowRight' || e.code === 'KeyL') {{
        nextCard();
      }} else if (e.code === 'ArrowLeft' || e.code === 'KeyH') {{
        prevCard();
      }}
    }});

    renderCard();
  </script>
</body>
</html>
"""
    if target:
        Path(target).write_text(html_content, encoding="utf-8")
    return html_content
