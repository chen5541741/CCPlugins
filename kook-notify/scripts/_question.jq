# Conservative local heuristic; discard quoted and fenced examples.
split("\n")
| reduce .[] as $line ({fence: false, lines: []};
    if ($line | test("^\\s*(```|~~~)")) then .fence = (.fence | not)
    elif .fence or ($line | test("^\\s*(>|    |\\t)")) then .
    else .lines += [$line] end)
| .lines | join("\n")
| test("(请(你|您)?(选择|确认|补充|提供|告知|告诉我)|需要(你|您)(选择|确认|补充|提供)|等待(你|您)(的)?(回答|回复|确认)|等(你|您)(回答|回复|确认)|你(希望|想要|选择|倾向|更喜欢).{0,100}[？?]|是否(确认|同意|允许|需要我|希望我).{0,100}[？?]|\\bplease\\s+(choose|confirm|provide|select|tell me)\\b|\\b(could|can|would) you\\s+(choose|confirm|provide|select|clarify).{0,100}\\?|\\b(which|what)\\s+.{0,80}\\b(do|would) you\\s+(prefer|want|choose|like).{0,80}\\?|\\bshall I\\b.{0,100}\\?|\\b(waiting for|awaiting) your (answer|reply|confirmation|input)\\b)"; "i")
