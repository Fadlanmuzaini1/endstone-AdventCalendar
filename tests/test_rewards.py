import conftest  # noqa: F401
import unittest

from endstone_advent_calendar.config_validator import validate_config
from endstone_advent_calendar.reward_manager import RewardManager, RewardStatus
from fakes import FakeLogger, FakePlayer, FakeServer


def build(rewards, **extra):
    res = validate_config({"rewards": rewards, **extra})
    assert not res.errors, res.errors
    server, log = FakeServer(), FakeLogger()
    mgr = RewardManager(server, log)
    errs = mgr.refresh(res.config)
    return mgr, server, log, errs


def items(*specs):
    return {"type": "item", "items": list(specs)}


class ItemRewards(unittest.TestCase):
    def test_basic_give(self):
        mgr, *_ = build({"1": items({"identifier": "minecraft:diamond", "amount": 10})})
        p = FakePlayer()
        r = mgr.give(p, 1)
        self.assertEqual(r.status, RewardStatus.OK)
        self.assertEqual(p.inventory.count("minecraft:diamond"), 10)

    def test_amount_over_max_stack_is_split(self):
        mgr, *_ = build({"1": items({"identifier": "minecraft:diamond", "amount": 100})})
        p = FakePlayer()
        self.assertEqual(mgr.give(p, 1).status, RewardStatus.OK)
        self.assertEqual([s.amount for s in p.inventory.slots if s], [64, 36])

    def test_full_inventory_changes_nothing(self):
        mgr, *_ = build({"1": items({"identifier": "minecraft:diamond", "amount": 5})})
        p = FakePlayer()
        p.inventory.fill()
        before = p.inventory.snapshot()
        r = mgr.give(p, 1)
        self.assertEqual(r.status, RewardStatus.INVENTORY_FULL)
        self.assertFalse(r.should_commit)
        self.assertEqual(p.inventory.snapshot(), before)

    def test_multi_item_rolls_back_first_when_second_does_not_fit(self):
        mgr, *_ = build({"1": items({"identifier": "minecraft:diamond", "amount": 5},
                                    {"identifier": "minecraft:cake", "amount": 3})})
        p = FakePlayer(size=3)
        p.inventory.fill()
        p.inventory.slots[0] = None
        p.inventory.slots[1] = None   # 2 slot kosong; diamond(1) + cake x3 (3 slot) tak muat
        before = p.inventory.snapshot()
        r = mgr.give(p, 1)
        self.assertEqual(r.status, RewardStatus.INVENTORY_FULL)
        self.assertEqual(p.inventory.snapshot(), before)
        self.assertEqual(p.inventory.count("minecraft:diamond"), 0)

    def test_partial_fit_same_item_rolls_back(self):
        mgr, *_ = build({"1": items({"identifier": "minecraft:diamond", "amount": 100})})
        p = FakePlayer(size=1)  # hanya muat 64
        r = mgr.give(p, 1)
        self.assertEqual(r.status, RewardStatus.INVENTORY_FULL)
        self.assertEqual(p.inventory.count("minecraft:diamond"), 0)

    def test_rollback_failure_is_partial_and_committed(self):
        mgr, _, log, _ = build({"1": items({"identifier": "minecraft:diamond", "amount": 100})})
        p = FakePlayer(size=1)
        p.inventory.broken_remove = True
        r = mgr.give(p, 1)
        self.assertEqual(r.status, RewardStatus.PARTIAL)
        self.assertTrue(r.should_commit)
        self.assertTrue(any(lvl == "critical" for lvl, _ in log.lines))

    def test_meta_name_lore_enchant(self):
        mgr, *_ = build({"1": items({
            "identifier": "minecraft:diamond_sword", "amount": 1, "name": "§bPedang",
            "lore": ["a", "b"], "enchantments": {"sharpness": 3}})})
        p = FakePlayer()
        self.assertEqual(mgr.give(p, 1).status, RewardStatus.OK)
        meta = next(s for s in p.inventory.slots if s)._meta
        self.assertEqual(meta.display_name, "§bPedang")
        self.assertEqual(meta.lore, ["a", "b"])
        self.assertEqual(meta._ench, {"minecraft:sharpness": 3})

    def test_unknown_item_disables_only_that_day(self):
        mgr, _, _, errs = build({
            "1": items({"identifier": "minecraft:not_real", "amount": 1}),
            "2": items({"identifier": "minecraft:emerald", "amount": 1})})
        self.assertEqual(len(errs), 1)
        self.assertIn("rewards.1", errs[0])
        self.assertFalse(mgr.has_reward(1))
        self.assertTrue(mgr.has_reward(2))
        self.assertEqual(mgr.give(FakePlayer(), 1).status, RewardStatus.FAILED)

    def test_rejected_enchant_is_reported_at_load(self):
        _, _, _, errs = build({"1": items({"identifier": "minecraft:diamond_sword", "amount": 1,
                                           "enchantments": {"minecraft:bogus": 1}})})
        self.assertEqual(len(errs), 1)
        self.assertIn("enchantment ditolak", errs[0])

    def test_describe(self):
        mgr, *_ = build({
            "1": items({"identifier": "minecraft:diamond", "amount": 10}),
            "2": items({"identifier": "minecraft:diamond", "amount": 1, "name": "Berlian"},
                       {"identifier": "minecraft:emerald", "amount": 2},
                       {"identifier": "minecraft:cake", "amount": 1}),
            "3": {"type": "command", "commands": ["say hi"]},
            "4": {"type": "command", "name": "16 Emerald", "commands": ["say hi"]}})
        self.assertEqual(mgr.describe(1), "10x Diamond")
        self.assertEqual(mgr.describe(2), "1x Berlian, 2x Emerald +1 lainnya")
        self.assertEqual(mgr.describe(3), "Hadiah Kejutan")
        self.assertEqual(mgr.describe(4), "16 Emerald")
        self.assertEqual(mgr.describe(9), "Belum diatur")


class CommandRewards(unittest.TestCase):
    def cmds(self, *c, **kw):
        return build({"3": {"type": "command", "commands": list(c)}},
                     messages={"prefix": "[P]"}, **kw)

    def test_placeholders_and_console_order(self):
        mgr, server, *_ = self.cmds('give "%player%" minecraft:emerald 16', "say %prefix% %player% d%day%")
        r = mgr.give(FakePlayer("Alex 7"), 3)
        self.assertEqual(r.status, RewardStatus.OK)
        self.assertEqual(server.dispatched, ['give "Alex 7" minecraft:emerald 16', "say [P] Alex 7 d3"])

    def test_first_command_fails_no_effect(self):
        mgr, server, *_ = self.cmds("fail1", "say ok")
        server.fail_on = {"fail1"}
        r = mgr.give(FakePlayer(), 3)
        self.assertEqual(r.status, RewardStatus.FAILED)
        self.assertFalse(r.should_commit)
        self.assertEqual(server.dispatched, [])

    def test_later_command_fails_is_partial_and_committed(self):
        mgr, server, log, _ = self.cmds("say one", "fail2", "say three")
        server.fail_on = {"fail2"}
        r = mgr.give(FakePlayer(), 3)
        self.assertEqual(r.status, RewardStatus.PARTIAL)
        self.assertTrue(r.should_commit)
        self.assertEqual(server.dispatched, ["say one"])      # berhenti di yang gagal
        self.assertTrue(any(lvl == "error" for lvl, _ in log.lines))

    def test_exception_in_dispatch_is_handled(self):
        mgr, server, *_ = self.cmds("boom now")
        server.raise_on = {"boom"}
        self.assertEqual(mgr.give(FakePlayer(), 3).status, RewardStatus.FAILED)

    def test_unsafe_player_name_never_dispatches(self):
        mgr, server, *_ = self.cmds('give "%player%" diamond 1')
        for bad in ['x" @a', "a\nb", "x;y"]:
            self.assertEqual(mgr.give(FakePlayer(bad), 3).status, RewardStatus.FAILED)
        self.assertEqual(server.dispatched, [])


class Validator(unittest.TestCase):
    def test_enchant_validation(self):
        res = validate_config({"rewards": {"1": items(
            {"identifier": "diamond_sword", "amount": 1, "enchantments": {"Sharpness": 3}}),
            "2": items({"identifier": "diamond_sword", "amount": 1, "enchantments": {"sharpness": 0}}),
            "3": items({"identifier": "diamond_sword", "amount": 1, "enchantments": ["x"]})}})
        self.assertEqual(res.config.rewards[1].items[0].enchantments, (("minecraft:sharpness", 3),))
        self.assertEqual(sorted(res.config.rewards), [1])
        self.assertEqual(len(res.errors), 2)


if __name__ == "__main__":
    unittest.main()
