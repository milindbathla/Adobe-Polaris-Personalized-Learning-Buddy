---
name: history-search
description: >
  Search the student's chat log broadly when one search is not enough: "everything you suggested for DSA this
  month", "all the changes I made since October". Inputs: question, from?, to?.
skills: [chat-history]
background: false
---
1. Split the question into 2-4 search terms (codes, topic words, "suggest", "change").
2. `chat.search` for each; `chat.get` around the best 3-5 hits; `chat.changes` when the question is about changes.
3. result = {"findings": [{date, session_id, seq, role, quote}], "changes": [{date, tool, status, what}],
             "not_found": [terms with no hits]}
4. No proposals. Quotes must be copied from tool results exactly.
