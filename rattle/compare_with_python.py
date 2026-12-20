import sys
from itertools import product
from multiprocessing import Pool
sys.path.insert(0, sys.argv[1])
from contracts.models import AccessFacts, Role
from contracts.states import EpicState, StoryState, TaskState, Event
from decisions.permissions import decide
rows = open(sys.argv[2]).read().split()
EV = [None] + [Event(x) for x in "start approve changes reject send_back answer ask change_code accept stop resume retry restart redesign cancel reopen confirm story_sent_back".split()]
CODE = dict(zip("allowed account_not_linked account_disabled missing_role jira_not_linked no_ticket_access no_repo_access service_account_denied".split(), "01234567"))
def facts(n):
    b = [bool(n >> i & 1) for i in range(12)]
    roles = {r for r, x in zip((Role.DEVELOPER, Role.ARCHITECT, Role.PRODUCT_OWNER, Role.ADMIN), b[2:6]) if x}
    return AccessFacts(linked=b[0], enabled=b[1], roles=roles, jira_linked=b[6], can_edit_ticket=b[7], can_touch_related=b[8], can_read_repo=b[9], can_write_repo=b[10], service_account_can_edit_ticket=b[11])
ALL = [facts(n) for n in range(4096)]
def check(state):
    kind = (EpicState, StoryState, TaskState).index(type(state))
    stage = 0 if state.name == "REOPENING" else 1 if state.name == "TO_ACCEPT" else 2
    n = bad = 0; first = None
    for ev, direct in product([None, *Event], (False, True)):
        e = EV.index(ev) if ev in EV else 19
        row = rows[((kind * 3 + stage) * 20 + e) * 2 + direct]
        for i, f in enumerate(ALL):
            n += 1
            if CODE[decide(f, state, ev, direct=direct).reason.value] != row[i]:
                bad += 1; first = first or (state, ev, direct, i)
    return n, bad, first
if __name__ == "__main__":
    assert len(rows) == 360
    with Pool(8) as pool: r = pool.map(check, [*EpicState, *StoryState, *TaskState], 1)
    print("states", len(r), "events", len(Event) + 1, "compared", sum(x[0] for x in r), "different", sum(x[1] for x in r), [x[2] for x in r if x[2]][:3])
