"""Расход токенов по сессии: python scripts/usage_stats.py <путь к .jsonl>"""
import json
import sys
from collections import Counter

path = sys.argv[1]
calls = {}  # message.id → usage (одно сообщение пишется несколькими строками)
for line in open(path, encoding="utf-8"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    m = e.get("message") or {}
    if e.get("type") == "assistant" and m.get("usage") and not e.get("isSidechain"):
        calls[m.get("id")] = (e.get("timestamp", ""), m["usage"], m.get("model"))

rows = sorted(calls.values())
tot = Counter()
spikes = []
for ts, u, model in rows:
    tot["input"] += u.get("input_tokens", 0)
    tot["cache_read"] += u.get("cache_read_input_tokens", 0)
    tot["cache_write"] += u.get("cache_creation_input_tokens", 0)
    tot["output"] += u.get("output_tokens", 0)
    if u.get("cache_creation_input_tokens", 0) > 50_000:
        spikes.append((ts[11:19], u["cache_creation_input_tokens"], u.get("cache_read_input_tokens", 0)))

print("вызовов модели:", len(rows))
for k, v in tot.items():
    print(f"  {k:12} {v:>13,}".replace(",", " "))
last = rows[-1][1]
print("контекст сейчас:", f"{last.get('cache_read_input_tokens', 0) + last.get('cache_creation_input_tokens', 0) + last.get('input_tokens', 0):,}".replace(",", " "), "токенов")
print("перезаписей кэша > 50k (каждая = весь контекст заново):", len(spikes), "на", f"{sum(s[1] for s in spikes):,}".replace(",", " "), "токенов")
for s in spikes[-8:]:
    print("  ", s[0], "запись", f"{s[1]:,}".replace(",", " "), "| чтение", f"{s[2]:,}".replace(",", " "))
print("модели:", Counter(r[2] for r in rows).most_common())
