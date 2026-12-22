# SPDX-License-Identifier: GPL-3.0-or-later
"""Many downloads in one go: adds up the sizes first, then fetches one asset after another."""
import os
import shutil
import time

from . import online

REST = 0.3          # seconds between two requests or assets, so the free sites don't mind
SPARE = 1 << 30     # this much always stays free on the drive


def sizes(items, limit, known, step=lambda n: None, stop=lambda: False, rest=REST):
    """([(item, choice)], items that can't be downloaded). limit: the biggest size to take, in K.
    known: {item id: choices} that were looked up before, and gets the new ones."""
    plan, bad = [], []
    for n, item in enumerate(items):
        if stop():
            raise online.Stopped
        options = known.get(item.id)
        if options is None:
            try:
                options = known[item.id] = online.choices(item)
            except (OSError, ValueError, KeyError) as e:
                if not isinstance(e, online.urllib.error.HTTPError):
                    raise                       # no internet: it would be the same for all others
                options = []
            if item.source == "Poly Haven":     # the others came with the list
                time.sleep(rest)
        if options:
            plan.append((item, options[online.best_choice(options, limit)]))
        else:
            bad.append(item)
        step(n + 1)
    return plan, bad


def total(plan):
    return sum(choice[1] for _, choice in plan)


def room(root):
    """Free bytes on the drive that root is on or will be on."""
    while not os.path.isdir(root):
        root = os.path.dirname(root)
    return max(0, shutil.disk_usage(root).free - SPARE)


def run(plan, root, step=lambda n, done: None, got=lambda item, folder: None, stop=lambda: False, rest=REST):
    """Downloads the plan. Returns (items that failed, items left, the error that ended it or None)."""
    failed, before, row = [], 0, 0
    for n, (item, choice) in enumerate(plan):
        left = [i for i, _ in plan[n:]]
        if stop():
            return failed, left, None
        try:
            folder = online.download(item, choice, root, lambda d, t: step(n, before + min(d, choice[1])), stop)
        except online.Stopped:
            return failed, left, None
        except (OSError, ValueError) as e:
            if getattr(e, "errno", 0) == 28:
                return failed, left, e
            failed.append(item)
            row += 1
            if row == 3:                        # the internet or the site is gone, not one asset
                return failed[:-3], [i for i in failed[-3:]] + left[1:], e
        else:
            row = 0
            got(item, folder)
        before += choice[1]
        step(n + 1, before)
        time.sleep(rest)
    return failed, [], None


def time_text(seconds):
    if seconds < 90:
        return "about a minute"
    if seconds < 90 * 60:
        return f"about {round(seconds / 60)} minutes"
    return f"about {round(seconds / 3600)} hours"
