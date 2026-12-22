# SPDX-License-Identifier: GPL-3.0-or-later
"""Many downloads in one go: adds up the sizes first, then fetches one asset after another."""
import os
import shutil
import time

from . import online

REST = 0.3          # seconds between two requests or assets, so the free sites don't mind
SPARE = 1 << 30     # this much always stays free on the drive
SAMPLE = 40         # with more sizes than this to ask for, some of each kind stand for the rest


class Gone(Exception):
    pass


def look_up(item, known, rest=REST):
    """What there is of an asset. known: {item id: choices} from before, and gets the new ones."""
    options = known.get(item.id)
    if options is None:
        options = known[item.id] = online.choices(item)
        if item.source == "Poly Haven":         # the others came with the list
            time.sleep(rest)
    return options


def _sample(items, known):
    """The items to ask the site about: all, or some of each kind."""
    ask = [i for i in items if i.source == "Poly Haven" and i.id not in known]
    if len(ask) <= SAMPLE:
        return ask
    out = []
    for kind in {i.type for i in ask}:
        part = [i for i in ask if i.type == kind]
        n = min(len(part), max(8, SAMPLE * len(part) // len(ask)))
        out += [part[k * len(part) // n] for k in range(n)]
    return out


def sizes(items, limit, known, step=lambda n, of: None, stop=lambda: False, rest=REST):
    """([(item, choice)], items that can't be downloaded). limit: the biggest size to take, in K.
    A choice without files is a guess at the size, looked up when it's that asset's turn."""
    ask = _sample(items, known)
    for n, item in enumerate(ask):
        if stop():
            raise online.Stopped
        try:
            look_up(item, known, rest)
        except (OSError, ValueError, KeyError) as e:
            if not isinstance(e, online.urllib.error.HTTPError):
                raise                           # no internet: it would be the same for all others
            known[item.id] = []
        step(n + 1, len(ask))
    seen = {}
    for item in ask:
        if known[item.id]:
            options = known[item.id]
            seen.setdefault(item.type, []).append(options[online.best_choice(options, limit)][1])
    plan, bad = [], []
    for item in items:
        if item.source == "Poly Haven" and item.id not in known:
            some = seen.get(item.type) or [0]
            plan.append((item, ("", sum(some) // len(some), None)))
            continue
        options = look_up(item, known, 0)
        if options:
            plan.append((item, options[online.best_choice(options, limit)]))
        else:
            bad.append(item)
    return plan, bad


def guessed(plan):
    return any(choice[2] is None for _, choice in plan)


def total(plan):
    return sum(choice[1] for _, choice in plan)


def room(root):
    """Free bytes on the drive that root is on or will be on."""
    while not os.path.isdir(root):
        root = os.path.dirname(root)
    return max(0, shutil.disk_usage(root).free - SPARE)


def run(plan, root, limit=2, known=None, step=lambda n, done: None, got=lambda item, folder: None,
        stop=lambda: False, rest=REST):
    """Downloads the plan. Returns (items that failed, items left, the error that ended it or None)."""
    known = {} if known is None else known
    failed, before, row = [], 0, 0
    os.makedirs(root, exist_ok=True)
    for n, (item, choice) in enumerate(plan):
        left = [i for i, _ in plan[n:]]
        if stop():
            return failed, left, None
        size = choice[1]
        try:
            if not os.path.isdir(root):         # a pulled out drive: never fill the system's instead
                raise Gone(f"{root} is gone. Is the drive still connected?")
            if choice[2] is None:
                options = look_up(item, known, rest)
                if not options:
                    raise ValueError("there's nothing to download")
                choice = options[online.best_choice(options, limit)]
            if choice[1] > room(root):
                raise OSError(28, "No space left on device")
            real = max(1, choice[1])
            folder = online.download(item, choice, root,
                                     lambda d, t: step(n, before + int(size * min(1, d / real))), stop)
        except online.Stopped:
            return failed, left, None
        except Gone as e:
            return failed, left, e
        except (OSError, ValueError, KeyError) as e:
            if getattr(e, "errno", 0) == 28:
                return failed, left, e
            failed.append(item)
            row += 1
            if row == 3:                        # the internet or the site is gone, not one asset
                return failed[:-3], failed[-3:] + left[1:], e
        else:
            row = 0
            got(item, folder)
        before += size
        step(n + 1, before)
        time.sleep(rest)
    return failed, [], None


def time_text(seconds):
    if seconds < 90:
        return "about a minute"
    if seconds < 90 * 60:
        return f"about {round(seconds / 60)} minutes"
    return f"about {round(seconds / 3600)} hours"
