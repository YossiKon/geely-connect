"""What Proximity Lock (proximity.py) makes of what the phones and the car say:
where the car stands, which phone is with it, and what that asks for. It sends
nothing and asks nobody.

A phone says where it is now and then, and can be tens of metres off. The car's
server has the car's place only from when it was last asked for, which can be a
street, or a day, before (#53). So a place counts once it was asked for where
the car stands now, and no single report opens the car.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from homeassistant.util.location import distance

from .helpers import number as finite_number
from .helpers import speed_is_stale, truthy, walk

UNLOCK, LOCK = "unlock", "lock"

# A command takes the car some seconds, in which one walks this many metres: the
# radius begins that much sooner for a phone that comes, and ends that much
# later for one that leaves.
_LEAD_M = 10
# However wide the radius, for opening it is no wider than this. A car that is
# unlocked and not opened locks itself again, after half a minute or so: whoever
# walks slowly has to be there by then. And nobody else should be there before.
_OPENS_AT_M = 20
# And however small, for locking it is no smaller than this: a phone beside the car
# is that far off now and then, and would lock it in front of its owner.
_LOCKS_AT_M = 20
# A return unlocks after two reports from this far beyond the radius, not longer
# ago than this, by two near ones in a row, and at a walk: two that say so within
# so many seconds, and none that is faster, in metres a second. A phone that lies
# indoors a street away is tens of metres off now and then, one way for minutes
# and then the other: by its place alone it would open the car at night.
_FAR_M, _FAR_FOR, _REPORTS = 50, timedelta(minutes=5), 2
_WALK_MS, _STEPS_FOR = (1, 4), timedelta(seconds=90)
# A phone that has been within this many metres for so many seconds stays there,
# and does not come to a car that stands near. Only one that really went away from
# there does: in the house beside the car, no error of its place opens it.
_STAYS_M, _STAYS_S = 75, 300
# A phone that knows its place to within this many metres is taken at its word;
# of what it is worse by, half counts as distance.
_EXACT_M = 10
# A phone in the car can be off as well. One report from further beyond the
# radius than this is enough to lock by, if it did not jump there; nearer, it
# takes two, but from a phone that reports no more often than this only a good
# one.
_SURELY_M, _OFTEN_S, _GOOD_M = 50, 30, 25
# A car this far from where it stood has moved, whatever its meters say.
_MOVED_M = 150
# A phone that rode here is first heard of this near a car just parked: it was on
# board, and walks away. It rode if it has come so far between two reports at
# more than a walk, or so far that it was no walk.
_WALKED_M, _RODE_M = 1000, (100, 1500)
# Bluetooth does not reach the car from further than this. A phone that has been
# without it for so many seconds has left, unless it said after so many that it
# is there still.
_LINK_M, _UNLINKED_S, _STAYED_S = 100, 120, 40
# How long after the car was asked for its place an answer can hold it; and when
# the place it had already is taken for the one, the car having nothing newer to
# say. But it can be one from the road: after a drive only if a phone that came
# along was this near to it. And how long after it was asked the car can have been
# used, and moved by a few metres that no meter shows, before it is asked again.
_LOCATED_S, _SAME_PLACE_S, _SAME_M, _USED_S = 8, 45, 30, 300
_LOOKS_S = (_LOCATED_S + 4, 26, _SAME_PLACE_S + 5)
# A car that is switched on and has not moved for this long stands.
_STANDS_S = 60
# Nobody at an unlocked car for this long: it is locked. With a phone connected to
# it somebody may sit there, but not all night long.
_OPEN_S, _LINKED_S = 600, 1800
# A phone that has said nothing for this long holds nothing up; and nothing is
# unlocked for one by a word that is older than this.
_SILENT_S, _FRESH_S = 3600, 60
# A server that does not answer is left alone for so many seconds, or for a tenth
# of the time that it has not answered for, up to so many.
_TRY_S = 60, 600
# A car last seen on the road is read again after so many seconds where no poll
# did, and less often, down to every so many, while the server has nothing new
# from it; and one that stands, so long after it was read, when a phone has moved
# on that can have been at it since: at this many metres a second, between one
# report and the next.
_ON_THE_ROAD_S, _NO_NEWS_S, _MOVED_ON_S, _HURRY_MS = 60, 1800, 300, 3
# A phone is asked where it is when it can have left the radius, at this many
# metres a second, and then after twice as long each time, so often in all:
# Android takes one such question a minute, and an iPhone hears two or three an
# hour for certain.
_STEP_MS, _ASKS, _ASK_S = 1.4, 4, (120, 240)
# What a phone said around a way to the car or from it is kept for the diagnostics
# report: so many of its words up to there, so many with those after it, none from
# more seconds away than these, and of so many ways.
_BEFORE, _IN_ALL, _AROUND_S, _WAYS = 12, 20, 300, 10


class Fix(NamedTuple):
    """Where a phone says it is, how well it knows, in metres, and how fast it
    moves, in metres a second, where it says so."""

    lat: float
    lon: float
    accuracy: float
    speed: float | None = None


class Car(NamedTuple):
    """What a reading of the car says that matters here."""

    place: tuple[float, float] | None
    moves: bool
    on: bool                                     # switched on, moving or not
    locked: bool | None
    open: tuple[str, ...]                        # what of it is, in words
    meters: tuple[float | None, ...]             # how far it has driven
    heard: Any                                   # when the server had this from it
    at: datetime


class Stay:
    """Where a phone stays: the middle of its reports from there, and since when."""

    def __init__(self, fix: Fix, at: datetime) -> None:
        self.place, self.since, self._reports = fix[:2], at, 1

    def goes_on(self, fix: Fix) -> bool:
        """Whether a report is from there still."""
        if metres_between(fix, self.place) - fix.accuracy > _STAYS_M:
            return False
        self._reports = min(self._reports + 1, 50)
        self.place = tuple(was + (now - was) / self._reports for was, now in zip(self.place, fix))
        return True


class Phone:
    """What is known of one phone."""

    def __init__(self) -> None:
        self.fix: Fix | None = None
        self.at: datetime | None = None
        # How long it had said nothing before; None: it said the same again. And
        # whether it was somewhere else all at once.
        self.quiet: float | None = 0
        self.jumped = False
        # Where it was first heard of since the car stands.
        self.got_out: Fix | None = None
        # With the car, when that was last certain; None: not compared yet with
        # the place where it stands now.
        self.near: bool | None = None
        # Since it was: when it was last well outside, and how many near reports
        # in a row there were then; and how many from outside while it was near.
        self.far: deque[datetime] = deque(maxlen=_REPORTS)
        self.back = self.out = 0
        # When it last said that it moves.
        self.steps: deque[datetime] = deque(maxlen=_REPORTS)
        self.stay: Stay | None = None
        # Its last place but for the small steps, and when it came there.
        self.spot: Fix | None = None
        self.moved_at: datetime | None = None
        # When it was last seen to ride.
        self.rode_at: datetime | None = None
        # When it was last heard of after it can have been at the car.
        self.passed_at: datetime | None = None
        # Connected to the car by Bluetooth, where it tells; and since when not
        # any more.
        self.linked: bool | None = None
        self.unlinked_at: datetime | None = None
        # When it was last asked, how often since it can have left, and in all.
        self.asked_at: datetime | None = None
        self.tries = self.asked = 0
        # For the diagnostics report: what was made of its last word, how many it
        # said and how many of them that it moves, and the seconds between one
        # place and the next while its owner is about.
        self.view = ""
        self.words = self.moving = 0
        self.gaps: deque[float] = deque(maxlen=30)

    def usual_gap(self) -> int | None:
        return round(sorted(self.gaps)[len(self.gaps) // 2]) if self.gaps else None


class Stand:
    """A car that stands: since when, and what is known of it there."""

    def __init__(self, car: Car) -> None:
        self.since = car.at
        # The place the server had as it came to stand, which can be one from
        # the road; and the one it stands at, asked for since.
        self.first = car.place
        self.place: tuple[float, float] | None = None
        self.asked_at: datetime | None = None
        # When it was last read, read locked, and read unlocked or switched on;
        # since when it is unlocked; and when somebody was last at it.
        self.seen_at = car.at
        self.locked_at: datetime | None = None
        self.used_at: datetime | None = None
        self.unlocked_since: datetime | None = None
        self.touched_at: datetime | None = None
        # How often it was locked because of that, and is open still.
        self.tries = 0


def metres_between(a, b) -> float:
    return distance(a[0], a[1], b[0], b[1]) or 0.0


def _since(then: datetime, now: datetime) -> float:
    return (now - then).total_seconds()


class Proximity:
    """Which phone asks for the car to be unlocked or locked."""

    def __init__(self, radius: float, unlocks: bool = True, locks: bool = True) -> None:
        self.radius, self.unlocks, self.locks = radius, unlocks, locks
        self.leaves = max(radius, _LOCKS_AT_M)   # where one leaves
        # Where it only locks: a place, and how many metres around it.
        self.home: tuple[float, float, float] | None = None
        self.phones: dict[str, Phone] = {}
        self.car: Car | None = None
        self.tried_at: datetime | None = None    # to read it, without an answer
        self.stand: Stand | None = None          # None: on the road, or not known
        # Where it stood before, and when it was last seen there: a phone that
        # has moved on since then may have been on board.
        self._before: tuple[float, float] | None = None
        self._left_after: datetime | None = None
        self.driven = False                      # since then, and not just moved
        # When it was last seen to have moved, and when the server last had
        # something new from it.
        self._moved_at: datetime | None = None
        self._news_at: datetime | None = None

    @property
    def place(self) -> tuple[float, float] | None:
        return self.stand.place if self.stand is not None else None

    # ------------------------------------------------------------ the car ---

    def read(self, car: Car) -> None:
        """Take a new reading of the car."""
        was, self.car, stand = self.car, car, self.stand
        if was is None or (car.heard != was.heard if car.heard is not None else car[:-2] != was[:-2]):
            self._news_at = car.at
        went = was is not None and any(
            a is not None and b is not None and a != b for a, b in zip(car.meters, was.meters))
        if car.moves or went or was is None:
            self._moved_at = car.at
        if car.moves or went or (stand is not None and stand.place and car.place
                                 and metres_between(car.place, stand.place) > _MOVED_M):
            self._drove_off(car)
            self.driven = car.moves or went
        if car.moves or self.stand is None and car.on and _since(self._moved_at, car.at) < _STANDS_S:
            return                               # on the road, or at a red light
        if self.stand is None:
            self.stand = Stand(car)
        self._see(self.stand, car)

    def _drove_off(self, car: Car) -> None:
        stand, self.stand = self.stand, None
        if stand is not None:
            self._before, self._left_after = stand.place or stand.first, stand.seen_at
        elif self._left_after is None:
            self._left_after = car.at
        for phone in self.phones.values():
            phone.near, phone.back, phone.out, phone.got_out = None, 0, 0, None
            phone.far.clear()
            if phone.unlinked_at is not None and (car.moves or phone.unlinked_at <= self._left_after):
                phone.unlinked_at = None         # not by leaving the car here

    def _see(self, stand: Stand, car: Car) -> None:
        stand.seen_at = car.at
        if car.locked:
            stand.locked_at, stand.tries = car.at, 0
        if car.locked is not False:
            stand.unlocked_since = None
        elif stand.unlocked_since is None:
            stand.unlocked_since = car.at
        if car.on or car.open:
            stand.touched_at, stand.tries = car.at, 0
        if car.on or car.locked is False:
            stand.used_at = car.at
        elif stand.used_at and stand.asked_at and _since(stand.asked_at, stand.used_at) > _USED_S:
            stand.asked_at = None                # and left again: where is it now?
        if car.place is None or stand.asked_at is None:
            return
        waited, known = _since(stand.asked_at, car.at), stand.place is not None
        if known or waited >= _LOCATED_S and car.place != stand.first or waited >= _SAME_PLACE_S and (
                not self.driven or self._got_out_at(car.place)):
            stand.place = car.place
        if stand.place is not None and not known:
            # What the phones said since it stands here can be compared now.
            for phone in self.phones.values():
                if phone.linked:
                    phone.near = True
                elif phone.at is not None and phone.at >= stand.since:
                    self._compare(phone)

    def _got_out_at(self, place: tuple[float, float]) -> bool:
        """Whether a phone that came along was at a place as the car came to
        stand, which then is none from the road. A vague word can be from
        anywhere."""
        return any(p.got_out is not None and self._came_along(p)
                   and metres_between(p.got_out, place) + p.got_out.accuracy <= 2 * _SAME_M
                   for p in self.phones.values())

    def linked(self, now: datetime) -> bool:
        """Whether a phone is connected to the car, and not just by a word of
        its own from long ago, or from further off than that can be."""
        return any(p.linked and p.near is not False and not p.out
                   and p.at is not None and _since(p.at, now) <= _SILENT_S
                   for p in self.phones.values())

    def nobody_at_it(self, now: datetime) -> bool:
        """Whether the car has stood unlocked for long enough with nobody at it:
        the house is within the radius, or a phone cannot say that it left. Twice
        as long each time that it was locked for that and did not stay so."""
        stand = self.stand
        if stand is None or stand.unlocked_since is None or self.no_answer(now):
            return False
        wait = (_LINKED_S if self.linked(now) else _OPEN_S) * 2 ** stand.tries
        return all(at is None or _since(at, now) >= wait
                   for at in (stand.unlocked_since, stand.touched_at))

    def no_answer(self, now: datetime | None = None) -> bool:
        """Whether the server gave none when the car was last to be read; with
        the time, whether that was so lately that it is not asked again yet."""
        read_at = self.car.at if self.car is not None else None
        if self.tried_at is None or read_at is not None and read_at >= self.tried_at:
            return False
        long = _since(read_at, self.tried_at) / 10 if read_at is not None else 0
        return now is None or _since(self.tried_at, now) < min(_TRY_S[1], max(_TRY_S[0], long))

    def unheard_of(self, now: datetime) -> bool:
        """Whether a car on the road has said nothing for so long that nobody
        can tell whether it stands somewhere by now, and unlocked."""
        return (self.car is not None and self.stand is None
                and _since(self._news_at, now) >= _NO_NEWS_S)

    def due(self, now: datetime) -> bool:
        """Whether the car is to be read although no phone asks for anything, as
        the polls may be rare or none."""
        if self.no_answer(now):
            return False
        if self.car is None:
            return True
        read_at = max(self.car.at, self.tried_at or self.car.at)
        if any(p.unlinked_at is not None and p.unlinked_at > read_at for p in self.phones.values()):
            return True
        age, stand = _since(read_at, now), self.stand
        if stand is None:
            quiet = _since(self._news_at, self.car.at)
            return age > min(_NO_NEWS_S, max(_ON_THE_ROAD_S, quiet))
        if stand.asked_at is not None:
            read, waited = _since(stand.asked_at, read_at), _since(stand.asked_at, now)
            if any(read < at <= waited for at in (_LOOKS_S if stand.place is None else _LOOKS_S[:1])):
                return True
        return age > _MOVED_ON_S and any(
            p.passed_at is not None and min(p.passed_at, p.moved_at) > self.car.at
            for p in self.phones.values())

    # --------------------------------------------------------- the phones ---

    def report(self, who: str, fix: Fix, at: datetime) -> None:
        """Take a phone's report."""
        phone = self.phones.setdefault(who, Phone())
        quiet = _since(phone.at, at) if phone.at is not None else 0
        if self.place is None or phone.fix is None or metres_between(phone.fix, self.place) <= (
                phone.fix.accuracy + self.radius + _LEAD_M + _HURRY_MS * quiet):
            phone.passed_at = at
        gone = metres_between(phone.fix, fix) if phone.fix is not None else 0
        # Further off within seconds than it can have come, at what it says of
        # its speed: it was wrong there or is wrong here, and did not walk.
        phone.jumped = 0 < quiet <= _OFTEN_S and gone - phone.fix.accuracy - fix.accuracy > (
            quiet * max(_WALK_MS[1], phone.fix.speed or 0, fix.speed or 0))
        if phone.jumped:
            phone.far.clear()
        if (fix.speed or 0) > _WALK_MS[1] or not phone.jumped and gone >= _RODE_M[0] and (
                gone >= _RODE_M[1] or gone > _WALK_MS[1] * quiet):
            phone.rode_at = at
        phone.quiet = None if phone.fix is not None and fix[:2] == phone.fix[:2] else quiet
        phone.fix, phone.at = fix, at
        phone.words += 1
        if phone.quiet and phone.quiet <= _AROUND_S and gone <= _WALK_MS[1] * phone.quiet:
            phone.gaps.append(phone.quiet)       # on foot, not at night or on the road
        if self.stand is not None and phone.got_out is None:
            phone.got_out = fix
        if (fix.speed or 0) >= _WALK_MS[0]:
            phone.steps.append(at)
            phone.moving += 1
        if phone.stay is None or not phone.stay.goes_on(fix):
            phone.stay = Stay(fix, at)
        if phone.spot is None or metres_between(fix, phone.spot) - fix.accuracy > _FAR_M:
            phone.spot, phone.moved_at = fix, at
        phone.view = "the car is not found"
        if self.place is not None:
            self._compare(phone)

    def link(self, who: str, linked: bool | None, at: datetime) -> None:
        """Take a phone's word on its Bluetooth connection to the car, which it
        has in the car, and beside it while the car is awake."""
        phone = self.phones.setdefault(who, Phone())
        if linked:
            phone.near, phone.unlinked_at = True, None
            phone.back = phone.out = 0
            phone.far.clear()
        elif phone.linked and linked is False:
            phone.unlinked_at = at
            if self.stand is not None:
                self.stand.touched_at = at
        phone.linked = linked

    def _where(self, phone: Phone) -> bool | None:
        """With the car, away from it, or None: not certain."""
        fix = phone.fix
        metres = metres_between(fix, self.place)
        if metres + max(0, fix.accuracy - _EXACT_M) / 2 <= min(self.radius, _OPENS_AT_M) + _LEAD_M:
            return True
        reach = max(self.leaves, _LINK_M) if phone.linked else self.leaves
        return False if metres - fix.accuracy > reach + _LEAD_M else None

    def _compare(self, phone: Phone) -> None:
        """Compare a phone's last report with where the car stands."""
        where = self._where(phone)
        if where is None:
            phone.back, phone.view = 0, "in between"
            return
        if phone.near is None:
            # The first certain word since the car stands here only says where
            # the phone is to begin with. But one that came along, and is not
            # beside the car any more, has left it.
            phone.near = where or self._walks_away(phone)
        if where:
            phone.out = 0
            if phone.unlinked_at is not None and _since(phone.unlinked_at, phone.at) >= _STAYED_S:
                phone.unlinked_at = None         # it was the car that went to sleep
            why = None if phone.near else self._stays_shut(phone)
            phone.view = f"near, but {why}" if why else "near"
            if phone.near or why:
                phone.near, phone.back = True, 0
                phone.far.clear()
            elif (phone.fix.speed or 0) > _WALK_MS[1]:
                phone.back, phone.view = 0, "near, but too fast"
            elif phone.quiet is None:
                phone.view = "near, but the same again"
            elif self._lately(phone, phone.steps, _STEPS_FOR):
                phone.back += 1
                phone.view = f"near, {phone.back} of {_REPORTS}"
            else:
                phone.view = "near, but no walk"
            return
        phone.back = 0
        if phone.quiet is None:
            phone.view = "away, the same again"
            return
        if phone.near and self.locks:
            seldom = phone.quiet > _OFTEN_S and phone.fix.accuracy <= _GOOD_M
            phone.out += _REPORTS if seldom else 1
            phone.view = f"leaves, {phone.out} of {_REPORTS}"
            return
        phone.near, phone.view = False, "away"
        if metres_between(phone.fix, self.place) - phone.fix.accuracy > self.radius + _FAR_M:
            phone.far.append(phone.at)
            lately = sum(phone.at - at <= _FAR_FOR for at in phone.far)
            phone.view = f"far, {lately} of {_REPORTS}"

    def _stays_shut(self, phone: Phone) -> str | None:
        """Why the car does not open for a phone that is near, if it does not: it
        only locks, or here; the phone was not far enough away lately, or it stays
        next door."""
        if not self.unlocks or self.home is not None and (
                metres_between(self.place, self.home) <= self.home[2]):
            return "it only locks"
        if not self._lately(phone, phone.far, _FAR_FOR):
            return "not from far away lately"
        if _since(phone.stay.since, phone.at) >= _STAYS_S:
            return "it stays hereabouts"
        return None

    @staticmethod
    def _lately(phone: Phone, times: deque[datetime], long: timedelta) -> bool:
        """Whether both of a phone's last two times are not longer ago."""
        return len(times) == _REPORTS and phone.at - times[0] <= long

    def _came_along(self, phone: Phone) -> bool:
        """Whether a phone may have been on board as the car came here: it was
        connected to it, or has moved on since the car was last seen where it
        stood before."""
        return bool(phone.linked) or phone.unlinked_at is not None or (
            self._left_after is not None and phone.moved_at is not None
            and phone.moved_at > self._left_after)

    def _walks_away(self, phone: Phone) -> bool:
        """Whether a phone that is not beside the car was on board a moment ago:
        one that rode, and is not far from here, or where the car stood before."""
        rode = phone.linked or phone.unlinked_at is not None or (
            self._left_after is not None and phone.rode_at is not None
            and phone.rode_at > self._left_after)
        return bool(rode) and metres_between(phone.fix, self.place) <= _WALKED_M and (
            self._before is None
            or metres_between(phone.fix, self._before) - phone.fix.accuracy > self.radius)

    def wish(self, who: str, now: datetime) -> str | None:
        """What a phone asks for: UNLOCK, LOCK or nothing. It asks until settle()."""
        phone = self.phones.get(who)
        if phone is None or self.stand is None:
            return None
        if phone.back >= _REPORTS:
            return UNLOCK if _since(phone.at, now) <= _FRESH_S else None
        if not self.locks or phone.near is False or phone.linked and not phone.out:
            return None
        if phone.out >= _REPORTS or phone.out and not phone.jumped and metres_between(
                phone.fix, self.place) - phone.fix.accuracy > self.leaves + _LEAD_M + _SURELY_M:
            return LOCK
        # In a garage nothing else may say that it left.
        lost = phone.unlinked_at
        return LOCK if lost is not None and _since(lost, now) >= _UNLINKED_S else None

    def decide(self, who: str, now: datetime) -> str | None:
        """What to do about a phone's wish, the car having just been read. What
        needs nothing is settled, but not for a car that is switched on."""
        want, car = self.wish(who, now), self.car
        if want is None or car.on:
            return None
        if want == UNLOCK and car.locked is not False:
            return UNLOCK
        if want == LOCK and car.locked is not True and not any(
                self._beside(other, now) for name, other in self.phones.items() if name != who):
            return LOCK
        self.settle(who, want)
        return None

    def settle(self, who: str, want: str) -> None:
        """A phone's wish was seen to, or there was nothing to do."""
        phone = self.phones[who]
        phone.near, phone.unlinked_at = want == UNLOCK, None
        phone.back = phone.out = 0
        phone.far.clear()

    def _beside(self, phone: Phone, now: datetime) -> bool:
        """Whether a phone may be with the car still. One that has said nothing
        for an hour, switched off or left at home, holds nothing up."""
        if phone.at is None or _since(phone.at, now) > _SILENT_S:
            return False
        return self._came_along(phone) if phone.near is None else phone.near and not phone.out

    def may_be_at_it(self, since: datetime) -> bool:
        """Whether a phone may be at the car itself, by what was heard of it
        after that; one that has said nothing since may be."""
        return any(p.near and (p.linked or p.at is None or p.at <= since or metres_between(
            p.fix, self.place) - p.fix.accuracy <= _LEAD_M) for p in self.phones.values())

    def asks(self, now: datetime) -> list[str]:
        """The phones to be asked now where they are: ones that may be walking
        away from an unlocked car."""
        stand = self.stand
        if not self.locks or stand is None or stand.unlocked_since is None:
            return []
        first, asked = min(_ASK_S[0], (self.leaves + 3 * _LEAD_M) / _STEP_MS), []
        for who, phone in self.phones.items():
            if phone.linked or phone.near is False:
                continue
            begins = max(at for at in (stand.unlocked_since, stand.touched_at, phone.unlinked_at)
                         if at is not None)
            if phone.asked_at is None or (
                    phone.asked_at < begins and _since(phone.asked_at, now) >= _OPEN_S):
                phone.tries = 0
            wait = min(_ASK_S[1], first * 2 ** phone.tries)
            if phone.tries < _ASKS and all(at is None or _since(at, now) >= wait
                                           for at in (phone.at, phone.asked_at, begins)):
                phone.asked_at = now
                phone.tries, phone.asked = phone.tries + 1, phone.asked + 1
                asked.append(who)
        return asked


class Ways:
    """What the phones said around their ways to the car and from it, for the
    diagnostics report. How often a phone speaks, how well it knows and whether it
    tells its speed is what all of this hangs on, and no two are alike."""

    def __init__(self) -> None:
        self._lately: dict[int, deque] = {}
        # Whether it was there when last certain, and where that was.
        self._there: dict[int, tuple[bool, tuple[float, float]]] = {}
        # Whose, where the car stood, when the phone was there or away, and what
        # it said.
        self._kept: deque[tuple[int, tuple[float, float], datetime, list]] = deque(maxlen=_WAYS)

    def heard(self, who: int, phone: Phone, place: tuple[float, float] | None, radius: float) -> None:
        """Take a phone's last report; the car stands there, or None: not known."""
        lately = self._lately.setdefault(who, deque(maxlen=_BEFORE))
        lately.append((phone.at, phone.fix, phone.view))
        for whose, _, when, said in self._kept:
            if whose == who and len(said) < _IN_ALL and _since(when, phone.at) <= _AROUND_S:
                said.append(lately[-1])
        if place is None:
            self._there.pop(who, None)
            return
        metres, (was, stood) = metres_between(phone.fix, place), self._there.get(who, (None, place))
        there = metres <= _OPENS_AT_M + _LEAD_M
        if not there and metres - phone.fix.accuracy <= radius + _FAR_M:
            return                               # neither
        self._there[who] = there, place
        if metres_between(stood, place) > _MOVED_M:
            was = None                           # it said nothing on the way here
        # One that was heard of on the road, and is a street away as the car is found,
        # came along. And one that rides away does so in the car.
        if was is not there and (was is not None or not there and len(lately) > 1 and (
                metres <= _WALKED_M)) and (there or (phone.fix.speed or 0) <= _WALK_MS[1]):
            self._kept.append((who, place, phone.at, [
                word for word in lately if _since(word[0], phone.at) <= _AROUND_S]))

    def report(self) -> list[dict[str, Any]]:
        """No phone's name and no place: when, and how far from the car."""
        return [{"at": when.isoformat(timespec="seconds"), "who": who, "said": [
            self._line(_since(when, at), metres_between(fix, place), fix, view)
            for at, fix, view in said]} for who, place, when, said in self._kept]

    @staticmethod
    def _line(seconds: float, metres: float, fix: Fix, view: str) -> str:
        far = f"{metres:.0f} m" if metres <= _WALKED_M else "over 1 km"
        speed = "" if fix.speed is None else (
            ", rides" if fix.speed > _WALK_MS[1] else f", {fix.speed:g} m/s")
        return f"{seconds:+.0f} s: {far}, +-{fix.accuracy:.0f}{speed}: {view}"


# What can stand open, by the names of its sensors in Home Assistant.
_OPENINGS = (("doorOpenStatusDriver", "the driver door"),
             ("doorOpenStatusPassenger", "the passenger door"),
             ("doorOpenStatusDriverRear", "the rear left door"),
             ("doorOpenStatusPassengerRear", "the rear right door"),
             ("trunkOpenStatus", "the trunk"), ("engineHoodOpenStatus", "the hood"))


def _number(value: Any) -> float | None:
    try:
        return finite_number(value)
    except (TypeError, ValueError):
        return None


def read_car(data: Any, at: datetime) -> Car:
    """A reading of the car, from a status answer."""
    from .device_tracker import _decode_coord
    from .lock import car_locked
    from .sensor import _engine_running

    def block(*path: str) -> dict:
        found = walk(data, ("vehicleStatus", *path))
        return found if isinstance(found, dict) else {}
    basic, more = block("basicVehicleStatus"), "additionalVehicleStatus"
    spot = basic.get("position")
    place = None
    # In China's own coordinates it is some hundreds of metres off, and one the
    # car does not trust itself can be anywhere.
    if (isinstance(spot, dict) and not truthy(spot.get("marsCoordinates"))
            and str(spot.get("posCanBeTrusted")).lower() not in ("false", "0")):
        lat = _decode_coord(spot.get("latitude"), max_abs=90.0)
        lon = _decode_coord(spot.get("longitude"), max_abs=180.0)
        if lat and lon:
            place = (lat, lon)
    # `usageMode`: 13 is driving and 11 switched on. An unlocked car that is off
    # reads 2, and a locked one 0 or 1, in every report posted so far. One that
    # is heated or cooled from afar can say that its engine runs (#72).
    moves = not speed_is_stale(basic) and (_number(basic.get("speed")) or 0) > 0
    on = str(basic.get("usageMode")) in ("11", "13") or bool(_engine_running(data)) and not truthy(
        block(more, "climateStatus").get("preClimateActive"))
    safety, trip = block(more, "drivingSafetyStatus"), block(more, "runningStatus")
    ajar = tuple(name for field, name in _OPENINGS if safety.get(field) in ("1", 1))
    # The odometer counts whole kilometres on most cars, the trip meters tenths.
    meters = (_number(block(more, "maintenanceStatus").get("odometer")),
              _number(trip.get("tripMeter1")), _number(trip.get("tripMeter2")))
    return Car(place, moves, on or moves, car_locked(data), ajar, meters,
               block().get("updateTime"), at)
