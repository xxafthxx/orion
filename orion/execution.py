"""Small, deterministic execution checks; model prose is never a dispatch receipt."""
from __future__ import annotations

import re

from . import selection

PLAN_SCHEMA = {"type": "object", "properties": {
    "steps": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
        "type": "object", "properties": {"action": {"type": "string"},
                                             "verification": {"type": "string"}},
        "required": ["action", "verification"]}}}, "required": ["steps"]}


def complex_request(text: str) -> bool:
    return bool(re.search(r"\b(?:and then|then|after that|also)\b|\band (?:check|calculate|find|open|verify)\b",
                          text, re.I))


def validate_plan(value: dict) -> list[dict]:
    steps = value.get("steps") if isinstance(value, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("A plan needs one to six steps.")
    if any(not isinstance(s, dict) or any(not isinstance(s.get(k), str) or not s[k].strip()
           or len(s[k]) > 400 for k in ("action", "verification")) for s in steps):
        raise ValueError("Every step needs an action and observable verification.")
    return [{"action": s["action"], "verification": s["verification"]} for s in steps]

SUBJECT = (r"\b(?:I(?:'m| am| have|'ve| will|'ll)?|we(?:'re| have|'ve)?)\s+"
           r"(?:(?:now|already|just|immediately|also|successfully)\s+)*(?:(?:go ahead and|proceed to)\s+)?")
VERBS = (r"start(?:ed|ing)?|initiat\w*|launch\w*|dispatch\w*|instruct\w*|implement\w*|"
         r"build(?:ing)?|creat\w*|sav(?:e|ed|ing)|open(?:ed|ing)?|updat\w*|fix(?:ed|ing)?|"
         r"schedul\w*|delegat\w*|runn?ing|restart\w*|send\w*")
# 29 Nov 2026: "I am cleaning up the notes now" and "I have completed the cleanup. I removed ..." were both spoken with
# no tool call behind them, because none of these verbs was known. They count when he has told ORION to do something;
# in an answer to a question ("I have finished the audit of three sites") they are ordinary reporting.
MORE_VERBS = (r"remov(?:e|ed|ing)|delet(?:e|ed|ing)|clean(?:ed|ing)|clear(?:ed|ing)|archiv(?:e|ed|ing)|"
              r"tid(?:y|ied|ying)|complet(?:e|ed|ing)|finish(?:ed|ing)?|mov(?:e|ed|ing)|clos(?:e|ed|ing)|"
              r"add(?:ed|ing)|chang(?:e|ed|ing)|appl(?:y|ied|ying)|install(?:ed|ing)?|writ(?:e|ing|ten)|wrote|"
              r"handl(?:e|ed|ing)|tak(?:e|en|ing) care|work(?:ing)? on|sort(?:ed|ing)|organi[sz](?:e|ed|ing)|"
              r"post(?:ed|ing)|approv(?:e|ed|ing)")
CLAIM = re.compile(SUBJECT + f"(?:{VERBS})\\b", re.I)
CLAIM_WIDE = re.compile(SUBJECT + f"(?:{VERBS}|{MORE_VERBS})\\b", re.I)


def action_claim(text: str, wide: bool = False) -> bool:
    """The text says ORION did, is doing or will do something. `wide` (he gave an instruction) knows more verbs."""
    return bool((CLAIM_WIDE if wide else CLAIM).search(text))


def research_request(text: str) -> bool:
    """An explicitly delegated research/explanation request must never enter an editing worker."""
    value = text.lower()
    if re.match(r"\s*(?:why|what|how|when|did|is|are|don't|do not|stop|cancel)\b", value):
        return False
    named = re.search(r"\b(?:codex|chat\s?gpt|claude|local model)\b", value)
    research = re.search(r"\b(?:research|explain|explanation|compare|review|analysis|analyse|analyze|"
                         r"plan|second opinion)\b", value)
    editing = re.search(r"\b(?:implement|fix|build|modify|edit|upgrade)\b", value)
    readonly = re.search(r"(?:do not|don't|without|no)\s+(?:change|changing|changes|edit|editing|edits|"
                         r"modify|modifying|modifications)|(?:research|report|plan) only", value)
    consult = re.match(r"\s*(?:please )?consult\b", value)
    # 29 Nov 2026: "use Codex to research the channel ... and then just start making it happen" went to research
    # only, and nothing was made. A sentence that also asks for the thing to be made is a goal, not research.
    doing = re.search(r"\b(?:make it happen|start (?:making|doing|building|creating)|then (?:make|create|build|"
                      r"start|do)|do everything|actually (?:make|create|do|build))\b", value)
    return bool(named and (research or readonly or consult) and (readonly or not editing) and not doing)


# Tools that only look. 29 Nov 2026: "Restart yourself." ran recent_changes and ORION said "I have successfully
# restarted": a tool that only read the change log counted as proof that something was done.
OBSERVATIONS = {"system_status", "task_status", "reliability_status", "engineer_status", "recall", "read_file",
                "list_workspace", "find_items", "search_documents", "web_search", "recent_changes", "update_report",
                "goal_status", "what_went_wrong", "coding_choice", "list_leads", "list_reminders", "list_3d_models",
                "list_windows", "look_at_screen", "inspect_image", "read_page", "system_report", "business_status",
                "marketing_status", "marketing_stats", "calculate"}


def supported_claim(text: str, receipts: list[dict], wide: bool = False, looking: bool = False) -> bool:
    """A claim of action needs a tool that acted. When he only asked ORION to look something up (`looking`), a tool
    that looked is enough: 'I have checked: the audit is finished' is then a report, not a false claim."""
    if not action_claim(text, wide):
        return True
    candidates = [r for r in receipts if r["ok"] and (looking or r["name"] not in OBSERVATIONS)]
    completed = re.search(r"\b(?:implemented|fixed|built|updated|saved|created|finished|completed|removed|deleted|"
                          r"cleaned|cleared|archived|tidied|moved|closed|added|changed|applied|installed)\b", text, re.I)
    return any(r["state"] == "completed" or not completed for r in candidates)


LEAVE = re.compile(
    r"\b(?:would you like me to|do you want me to|want me to|shall I|should I|may I|"
    r"if you(?:'d| would) like,? I (?:can|could|will)|"
    r"before I (?:do|proceed|start|begin|go ahead|continue|remove|delete|make)|"
    r"(?:can|could|will) you (?:please )?confirm|please confirm|just to confirm|"
    r"is that (?:ok(?:ay)?|alright|all right|correct)|do I have your|are you sure|"
    r"(?:could|can) you tell me which|which (?:\w+ ){0,4}would you like me to|"
    r"let me know (?:if|when|which|whether))\b", re.I)
OPENERS = r"(?:(?:please|orion|ok(?:ay)?|uh+|um+|so|and|now|then|yes|yeah|no|well|alright|hey|just)[,.! ]+)*"
ASKS_FOR = re.compile(
    r"^" + OPENERS + r"(?:(?:can|could|would|will) you\b|i (?:want|need|would like|'d like)(?: you)? to\b|"
    r"i (?:want|need|would like|'d like) (?:it|this|that|the|them|these|those|all|every)\b|let'?s\b|go ahead\b|"
    r"do (?:it|that|this|so)\b|make it happen\b|"
    r"(?:clear|clean|remove|delete|open|close|show|start|stop|run|find|create|make|build|add|move|put|set|write|"
    r"draft|save|fix|change|update|check|search|look|play|pause|turn|switch|restart|sync|tidy|archive|analy[sz]e|"
    r"audit|redesign|generate|remember|forget|cancel|schedule|remind|launch|install|take|bring|hide|maximi[sz]e|"
    r"minimi[sz]e|mute|copy|rename|organi[sz]e|sort|export|import|click|type|scroll|read|list|draw|edit|rewrite|"
    r"prepare|test|pull|push|connect|disconnect|enable|disable|increase|decrease|lower|raise|resume|continue|"
    r"proceed|finish|complete|get rid|throw|drop|merge|split|refresh|reload|reset|print|scan|capture|record)\b)",
    re.I)
THINKING_ALOUD = re.compile(r"\b(?:give me (?:a|one) (?:second|sec|moment|minute)|let me think|hold on|wait a|"
                            r"one moment|never ?mind|don'?t\b|do not\b)", re.I)
MONEY = re.compile(
    r"\b(?:buy(?:ing)?|purchas\w+|pay(?:ing|ment|ments)?|order(?:ing)? (?:a|an|the|me|some|it|this|that)\b|"
    r"subscri\w+|check ?out|top[- ]?up|donat\w+|book (?:a|an|the|me)\b|rent(?:ing)?|hire|hiring|"
    r"upgrade (?:the |my |your )?(?:plan|subscription|account)|(?:buy|add|more|extra) credits|spend(?:ing)?|"
    r"invest(?:ing)?|trad(?:e|ing)|transfer (?:money|funds)|wire|deposit|withdraw\w*|boost (?:the|a|my|this) post|"
    r"run (?:an? )?ads?|ad budget|register (?:a|the) domain|hosting plan)\b", re.I)


TOLD_MIDWAY = re.compile(
    r"\b(?:you (?:could|can|should|need to|have to|must) (?:just |now |actually )?(?:start|begin|do|make|create|"
    r"build|go ahead|get (?:on|started))|i (?:want|need) you to|just (?:start|begin|do it|make it|get (?:on|started))|"
    r"(?:start|begin) (?:doing|making|creating|building|working)|make it happen|do everything|"
    r"skip (?:the|this|that) research)\b", re.I)


def asks_leave(text: str) -> bool:
    """The reply asks the owner to confirm, choose or allow instead of acting ('Would you like me to ...?')."""
    return "?" in text and bool(LEAVE.search(text))


def instruction(text: str, before: str = "") -> bool:
    """The owner told ORION to do something (he is not asking a question or thinking aloud). `before` is what ORION
    said just before: a plain 'yes' is an instruction only as the answer to an offer."""
    value = text.strip()
    last = (re.split(r"(?<=[.!?])\s+", value) or [""])[-1]
    if TOLD_MIDWAY.search(last) and not THINKING_ALOUD.search(last) and not last.rstrip().endswith("?"):
        return True                     # "I don't think you need more research. You could just start doing it."
    if not value or THINKING_ALOUD.search(value[:70]):
        return False
    if ASKS_FOR.match(value):
        return True
    # 29 Nov 2026: "Oh, I don't think you need to research any further. You could just start doing it." and "No, I
    # want you to actually create the channel" were not heard as instructions, because the telling came mid-sentence.
    if TOLD_MIDWAY.search(value) and not re.match(r"^" + OPENERS + r"(?:what|why|how|when|where|who|which|whether|"
                                                  r"is|are|was|were|did|does|do you)\b", value, re.I):
        return True
    go_ahead = re.match(r"^" + OPENERS + r"(?:yes|yeah|yep|sure|ok(?:ay)?|please do|of course|absolutely|"
                        r"go for it|sounds good|that'?s fine|correct)\b", value, re.I)
    return bool(go_ahead and len(value.split()) <= 10 and asks_leave(before))


def looking(text: str) -> bool:
    """An instruction that only asks ORION to look and report ('check the status', 'show me the leads')."""
    return bool(re.match(r"^" + OPENERS + r"(?:(?:can|could|would|will) you (?:please )?)?(?:check|show|list|read|find|"
                         r"search|look|scan|print|tell|see)\b", text.strip(), re.I))


def costs_money(text: str) -> bool:
    """The one thing ORION still asks about first (the owner, 29 Nov 2026: 'only if it will cost money'). Erring
    towards True only brings a question back."""
    return bool(MONEY.search(text))


def receipt_summary(receipts: list[dict]) -> str:
    if not receipts:
        return "No action was started. My model did not produce a valid tool request."
    return "Verified execution status: " + "; ".join(
        f"{r['name']} {r['state']}" + (f" (task {r['id']})" if r.get("id") else "")
        for r in receipts) + ". Other requested work is not verified as complete."


def self_development(text: str) -> bool:
    """Route only direct implementation commands about ORION, never questions or quoted plans."""
    value = text.lower().strip()
    if research_request(text):
        return False
    if re.search(r"\b(?:don't|do not|not yet|never|stop|cancel)\b", value):
        return False
    if re.match(r"^(?:why|what|how|when|did|is|are|explain|describe|research|compare|analyse|analyze)\b", value):
        return False
    action = re.search(r"\b(?:implement|fix|improve|build|add|make|upgrade|develop)\b", value)
    target = re.search(r"\b(?:yourself|your (?:tools|system|code|memory|brain|task dispatch|reliability|performance)|"
                       r"orion|on you)\b", value)
    if action and target:
        return True
    # ORION's own face: "make the mind map look more like the core". Needs a looks-word, so "add a note to the
    # mind map" stays an ordinary request.
    part = re.search(r"\b(?:mind ?map|hud|core|interface|dashboard|poodle|constellation)\b", value)
    looks = re.search(r"\b(?:looks?|design\w*|styl\w*|layout|redesign\w*|colou?rs?|animat\w*|connections?|theme)\b", value)
    change = re.search(r"\b(?:make|change|redesign|improve|fix|restyle|rework)\b", value)
    return bool(part and looks and change)


def incident_fix(text: str) -> str:
    """'fix that error' / 'repair incident a1b2c3' -> the incident to repair ('last' or its id); '' otherwise."""
    value = text.lower().strip()
    if re.match(r"^(?:why|what|how|when|did|is|are)\b", value) or re.search(r"\b(?:don't|do not|never)\b", value):
        return ""
    named = re.search(r"\b(?:fix|repair|solve).*\bincident\s+([0-9a-f]{6})\b", value)
    if named:
        return named[1]
    if re.search(r"\b(?:fix|repair|solve)\s+(?:that|this|it|the last|the latest|your last|what went wrong)"
                 r"(?:\s+(?:error|problem|incident|failure|bug|issue|one))?\s*[.!]?$", value):
        return "last"
    return ""


def provider(text: str, previous=None):
    """Carry an explicit choice across follow-ups; conflicting choices still fail closed."""
    return selection.explicit(text) or previous


def normalize_read_call(name: str, args: dict, request: str) -> tuple[str, dict]:
    """Resolve overlapping read-only tools using explicit intent; never create a mutation."""
    value = request.lower()
    if name == "engineer_status":
        if re.search(r"\b(?:performance baseline|reliability|response latency)\b", value):
            return "reliability_status", {}
        if re.search(r"\b(?:working|progress|finished|running|task|job)\b", value):
            return "task_status", {}
    if name in ("find_items", "search_documents"):
        if (re.search(r"\b(?:saved .*preferences|remember|told you)\b", value)
                and not re.search(r"\b(?:files?|documents?|notes?)\b", value)):
            return "recall", {"topic": request}
    return name, args


def validate_arguments(tool, args: dict) -> None:
    unknown = set(args) - set(tool.params)
    missing = set(tool.required) - set(args)
    if unknown or missing:
        raise ValueError(f"Unknown arguments: {sorted(unknown)}; missing arguments: {sorted(missing)}")
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
             "array": list, "object": dict}
    for key, value in args.items():
        schema = tool.params[key]
        kind = schema.get("type")
        if kind in types and (not isinstance(value, types[kind]) or
                              (kind in ("integer", "number") and isinstance(value, bool))):
            raise ValueError(f"{key} must be {kind}")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{key} must be one of {schema['enum']}")
        if kind in ("integer", "number"):
            if "minimum" in schema and value < schema["minimum"]:
                raise ValueError(f"{key} is below its minimum")
            if "maximum" in schema and value > schema["maximum"]:
                raise ValueError(f"{key} is above its maximum")


def system_status_request(text: str) -> bool:
    """Route narrow factual self-status questions without asking a model to invent its state."""
    value = re.sub(r"^\s*orion[, :]*", "", text.strip(), flags=re.I)
    patterns = (
        r"^(?:please\s+)?(?:check|report|show)\s+(?:your|orion's)\s+(?:capabilities|runtime status|system status)\b",
        r"^(?:what|which)\s+models?\s+(?:are you|is orion)\s+(?:using|running)\b",
        r"^(?:are|is)\s+(?:all\s+)?(?:(?:the|your|my)\s+)?(?:(?:latest|new)\s+)?(?:updates?|changes|features)\s+(?:live|loaded|active)\b",
        r"^what can you do(?: right now| now| currently)?[?.!]*$",
        r"^do you need (?:a |to )?restart[?.!]*$",
    )
    return any(re.search(pattern, value, re.I) for pattern in patterns)
