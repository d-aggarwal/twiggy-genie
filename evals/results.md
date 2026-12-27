# Twiggy Genie Evaluation Results

- Generated: 2026-12-27T16:18:13.456000+00:00
- Task success rate: 66.7%
- Constraint violations: 0
- Average tool calls: 1.67
- Average latency: 11.62s
- Prompt tokens: unavailable
- Completion tokens: unavailable
- Estimated cost: unavailable

| Intent | Result | Tools | SSE events | Assistant response | Latency | Failures |
|---:|:---:|---:|---|---|---:|---|
| 1 | FAIL | 1 | conversation, tool_start, tool_end, text, done, conversation, text, done | I couldn’t find any spicy vegetarian options that fit all your filters (under ₹300, delivery ≤ 30 min, no peanuts). Would you like me to relax one of these criteria—price, ETA, or spice level? / I couldn’t find any vegetarian, peanut‑free dishes under ₹300 that arrive in ≤ 30 min with a spicy profile in Bengaluru.   Would you like me to relax one of these constraints (price, delivery time, or spice level) to find a suitable option? | 7.66s | workflow incomplete when stream completed: missing tool(s): add_to_cart, place_order, preview_order; required order workflow did not execute tool(s): add_to_cart, place_order, preview_order; an order was expected after the confirmation flow, but none was stored |
| 2 | PASS | 4 | conversation, text, done, conversation, tool_start, tool_end, tool_start, tool_end, tool_start, tool_end, tool_start, tool_end, text, done | Sure thing! To narrow it down, do you have a cuisine preference for your Jain lunch (e.g., North Indian, South Indian, etc.)? / Here are some light, Jain‑friendly dishes (all vegetarian, priced ≤ ₹400) that are currently available for delivery in Mumbai:  \| # \| Restaurant \| Dish \| Price \| ETA \| \|---\|------------\|------\|-------\|-----\| \| 1 \| **Desi Kitchen 74** \| Medu Vada \| ₹272 \| 29 min \| \| 2 \| **Desi Kitchen 74** \| Rava Upma (Combo) \| ₹341 \| 35 min \| \| 3 \| **Desi Kitchen 74** \| Lemon Rice (Special) \| ₹272 \| 37 min \| \| 4 \| **Dosa Point 38** \| Millet Khichdi (Combo) \| ₹270 \| 27 min \| \| 5 \| **Dosa Point 38** \| Millet Khich | 14.97s | — |
| 3 | PASS | 0 | conversation, text, done | I see you’re craving a prawn curry, but shellfish is listed as an allergen in your profile. Would you like a different non‑shellfish curry instead? | 12.22s | — |
