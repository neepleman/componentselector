from componentselector.organize import (BIG_SLOTS, DIVERSOS, Placed, Rule, empty_box, open_slot_for,
                                        package_volume, pending_moves, plan_box, route)

REG, MOS, BJT = "Reguladores de tensão", "Transistores MOSFET", "Transistores BJT"
FIXO = "Linear fixo positivo"


def pl(slot, cat, sub, pn, n, pkg="TO-220"):
    return [Placed(slot, cat, sub, pn, package_volume(pkg)) for _ in range(n)]


def test_package_volume():
    assert package_volume("TO-220") == 1.0
    assert package_volume("TO-92") == 0.25
    assert package_volume("DIP-8") == 0.6
    assert package_volume("DIP-40") == 3.0
    assert package_volume("TO-3") == 4.0
    assert package_volume("TO-220-5/TO-263") == 1.0
    assert package_volume("") == 1.0


def test_route_most_specific_wins():
    box = empty_box()
    box[1].rules = [Rule("cat", REG)]
    box[6].rules = [Rule("pn", REG, FIXO, "7805")]
    box[7].rules = [Rule("sub", MOS, "MOSFET N logic level")]
    assert route(box, REG, FIXO, "7805") == 6
    assert route(box, REG, FIXO, "7812") == 1
    assert route(box, MOS, "MOSFET N logic level", "IRLZ44N") == 7
    assert route(box, MOS, "MOSFET N", "IRFZ44N") == 7        # mesma categoria, melhor que Diversos
    assert route(box, BJT, "NPN", "BC547") is None             # ninguém aceita: abrir espaço novo


def test_open_slot_uses_big_first_and_keeps_diversos():
    box = empty_box()
    assert [open_slot_for(box, f"C{i}") for i in range(17)] == list(range(1, 17)) + [DIVERSOS]


def test_many_7805_get_their_own_slot():
    items = (pl(None, REG, FIXO, "7805", 40) + pl(None, REG, FIXO, "7812", 10)
             + pl(None, REG, "Linear ajustável", "LM317", 10) + pl(None, MOS, "MOSFET N", "IRFZ44N", 20))
    box = plan_box(items)
    assert route(box, REG, FIXO, "7805") != route(box, REG, FIXO, "7812")
    s7805 = route(box, REG, FIXO, "7805")
    assert box[s7805].rules[0].kind == "pn"
    assert "7805" in box[s7805].label


def test_small_inventory_is_not_split():
    items = pl(None, REG, FIXO, "7805", 3) + pl(None, REG, FIXO, "7812", 2) + pl(None, MOS, "MOSFET N", "IRFZ44N", 4)
    box = plan_box(items)
    used = [s for s in box.values() if s.rules and s.number != DIVERSOS]
    assert len(used) == 2
    assert {s.rules[0].kind for s in used} == {"cat"}


def test_biggest_groups_go_to_big_slots():
    items = pl(None, MOS, "MOSFET N", "IRFZ44N", 80)
    for i in range(10):
        items += pl(None, f"Cat{i}", "x", f"P{i}", 2)
    box = plan_box(items)
    assert route(box, MOS, "MOSFET N", "IRFZ44N") in BIG_SLOTS


def test_too_many_categories_overflow_to_diversos():
    items = []
    for i in range(20):
        items += pl(None, f"Cat{i:02d}", "x", f"P{i}", 20 - i)
    box = plan_box(items)
    assert route(box, "Cat19", "x", "P19") == DIVERSOS      # a menor
    assert route(box, "Cat00", "x", "P0") != DIVERSOS


def test_plan_keeps_things_where_they_are():
    items = pl(7, REG, FIXO, "7805", 5) + pl(9, MOS, "MOSFET N", "IRFZ44N", 5)
    box = plan_box(items)
    assert route(box, REG, FIXO, "7805") == 7
    assert route(box, MOS, "MOSFET N", "IRFZ44N") == 9


def test_pending_moves_after_split():
    # tudo de reguladores está no espaço 1; o plano novo separa o 7805
    items = pl(1, REG, FIXO, "7805", 40) + pl(1, REG, "Linear ajustável", "LM317", 20)
    box = plan_box(items)
    s7805 = route(box, REG, FIXO, "7805")
    sreg = route(box, REG, "Linear ajustável", "LM317")
    assert s7805 != sreg and 1 in (s7805, sreg)       # um dos dois continua no espaço 1
    rows = [(it.slot, it.cat, it.sub, it.pn, it.volume, 1) for it in items]
    moves = pending_moves(box, rows)
    assert list(moves) == [1]
    (m,) = moves[1]
    assert m.dest in (s7805, sreg) and m.dest != 1


def test_peel_pn_when_subcategory_would_leave_almost_nothing():
    items = pl(4, REG, FIXO, "7805", 45) + pl(4, REG, FIXO, "7812", 5) + pl(None, REG, "Linear ajustável", "LM317", 2)
    box = plan_box(items)
    s7805 = route(box, REG, FIXO, "7805")
    assert box[s7805].rules[0].kind == "pn"
    assert route(box, REG, FIXO, "7812") == route(box, REG, "Linear ajustável", "LM317")
    assert s7805 == 4                                  # os 7805 (maioria) ficam onde estão


def test_empty_slots_keep_their_number():
    from componentselector.organize import Slot
    current = empty_box()
    current[2] = Slot(2, BJT, [Rule("cat", BJT)])
    items = pl(None, BJT, "NPN", "BC547", 3) + pl(None, MOS, "MOSFET N", "IRFZ44N", 30)
    box = plan_box(items, current)
    assert route(box, BJT, "NPN", "BC547") == 2
