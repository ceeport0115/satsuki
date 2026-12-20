"""整季外掛字幕配對。規劃只讀，套用時僅新增已確認的檔案。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import unicodedata

import engine


VIDEOS = frozenset(".mkv .mp4 .avi .m4v .mov .webm .ts .m2ts .mpg .mpeg .wmv .flv .ogm .rmvb .vob".split())
SUBTITLES = frozenset(".srt .ass .ssa .vtt .smi .sami .ttml .sbv .sup .sub .idx".split())
_LIMIT = 64 * 1024 * 1024
_DIGITS = "零〇一二三四五六七八九十百兩"
_NUM = r"(?:[0-9]{1,3}|[" + _DIGITS + r"]{1,5})"
_SEASON = re.compile(
    r"(?:第\s*(" + _NUM + r")\s*季|(?<![a-z])s(?:eason)?[\s._-]*(\d{1,2})(?!\d))", re.I)
_EPISODE = re.compile(
    r"第\s*(" + _NUM + r")\s*[集話\u8bdd回幕]"
    r"|(?<![a-z])e(?:p(?:isode)?)?[\s._-]*(\d{1,3})(?!\d)"
    r"|[\[【(]\s*(\d{1,3})(?:v\d+)?\s*[\]】)]", re.I)
_CROSS = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{1,3})(?!\d)", re.I)
_RANGE = re.compile(r"(?<!\d)(?:\d{1,3})(?:集|話)?\s*(?:~|[-–—+&])\s*(?:e(?:p)?|第)?\d{1,3}(?!\d)", re.I)
_TECH = re.compile(
    r"(?<![a-z0-9])(?:[xh][.]?26[45]|hevc|av[01]|[48]k|(?:360|480|576|720|1080|1440|2160)[pi]|"
    r"web[ ._-]?dl|web[ ._-]?rip|bluray|bdrip|aac|flac|hdr|(?:8|10)bit)(?![a-z0-9])", re.I)
_LANG = (
    r"zh(?:[-_](?:hant|hans|tw|cn|hk)){0,2}|(?:en|ja|ko|pt|es|fr|de|ru|it|th|ar|id|vi)(?:[-_][a-z]{2})?"
    r"|eng|jpn|jap|jp|jpncht|jpnchs|kor|chi|zho|chs|cht|tc|sc|big5|gb|cn|tw|hant|hans|chinese|japanese|english"
    r"|[繁簡]體中文|[繁簡]體|[繁簡]中|中[繁簡]|中文|日文|英文|日語|英語|雙語|[繁簡中英日]{1,4}(?:雙語)?"
    r"|forced|sdh|cc|default|signs|songs|commentary|full|bilingual")
_TRACK = re.compile(r"(^|[\s._\-【\[（(])(" + _LANG + r")[\]】)）]?\s*$", re.I)
_TAG = re.compile(r"[\[【(](" + _LANG + r")[\]】)]", re.I)
_GENERIC = re.compile(r"^(?:sub(?:title)?s?|track|字幕|外掛字幕|台詞|字幕組|video|影片)?$", re.I)


@dataclass(frozen=True)
class Match:
    video: Path | None
    source: str
    target: Path | None
    issue: str = ""
    _item: _Item | None = field(default=None, repr=False)
    _video_stamp: tuple = field(default=(), repr=False)
    _tags: tuple = field(default=(), repr=False)


@dataclass(frozen=True)
class _Item:
    path: Path
    stamp: tuple
    member: str = ""
    size: int = 0

    @property
    def display(self):
        return f"{self.path} › {self.member}" if self.member else str(self.path)

    @property
    def leaf(self):
        return PurePosixPath(self.member) if self.member else self.path


@dataclass(frozen=True)
class _Name:
    stem: str
    title: str
    season: int | None
    episode: int | None
    tags: tuple[str, ...] = ()
    ambiguous: bool = False


def _key(text):
    return unicodedata.normalize("NFKC", str(text)).casefold()


def _number(value):
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    value = value.replace("〇", "零").replace("兩", "二")
    if "十" not in value and "百" not in value:
        return int("".join(str(digits.index(c)) for c in value))
    n = 0
    for unit, weight in (("百", 100), ("十", 10)):
        if unit in value:
            high, value = value.split(unit, 1)
            if len(high) > 1 or high and high not in digits:
                return -1
            n += (digits.index(high) if high else 1) * weight
        value = value.lstrip("零")
    return n + (digits.index(value) if len(value) == 1 and value in digits else 0) if len(value) <= 1 else -1


def _tracks(stem):
    """只繼承可辨識的語言與軌別。不能以壓縮檔內的路徑指定輸出位置。"""
    tracks = []
    while (match := _TRACK.search(stem)):
        tracks.insert(0, match.group(2))
        stem = stem[:match.start()].rstrip()
    for match in _TAG.finditer(stem):
        tracks.append(match.group(1))
    return _TAG.sub(" ", stem), tuple(dict.fromkeys(tracks))


def _parse(stem, subtitle=False):
    raw = unicodedata.normalize("NFKC", stem)
    stem, tags = _tracks(raw) if subtitle else (raw, ())
    text = _TECH.sub(" ", stem.casefold())
    seasons = {_number(a or b) for a, b in _SEASON.findall(text)}
    episodes = {_number(a or b or c) for a, b, c in _EPISODE.findall(text)}
    for a, b in _CROSS.findall(text):
        seasons.add(int(a))
        episodes.add(int(b))
    bad = bool(_RANGE.search(text)) or bool(re.search(r"\d{1,3}[.]\d(?!\d)", text) and episodes)
    text = _CROSS.sub(" ", _EPISODE.sub(" ", _SEASON.sub(" ", text)))
    text = re.sub(r"[\[【(][^\]】)]*[\]】)]", " ", text).strip(" ._-")
    if not episodes:
        bare = re.search(r"(?:^|[\s._-])(\d{1,3})(?:v\d+)?$", text)
        if bare and not re.search(r"\d[.]\d+$", text):
            n = int(bare.group(1))
            if n not in {264, 265, 360, 480, 576, 720}:
                episodes.add(n)
                text = text[:bare.start()]
    bad |= len(seasons) > 1 or len(episodes) > 1 or -1 in seasons or -1 in episodes
    title = re.sub(r"[\W_]+", "", text)
    if _GENERIC.fullmatch(title):
        title = ""
    return _Name(stem.casefold().strip(), title, next(iter(seasons), None),
                 next(iter(episodes), None), tags, bad)


def _container(path):
    stem = path.name
    # 先去除 .001 與 .tar.gz 等多段副檔名。
    for suffix in (".001", ".tar.gz", ".tar.bz2", ".tar.xz", ".tar.lzma"):
        if stem.casefold().endswith(suffix):
            stem = stem[:-len(suffix)]
    if engine.is_archive(stem):
        stem = Path(stem).stem
    return _parse(stem, True)


def _describe(item, archive=None):
    leaf = item.leaf
    name = _parse(leaf.stem, True)
    parent = _parse(leaf.parent.name, True)
    season = name.season
    if parent.season is not None and not parent.ambiguous:
        if season is not None and season != parent.season:
            return replace(name, ambiguous=True)
        season = parent.season
    tags = name.tags or (parent.tags if not parent.title else ())
    name = replace(name, season=season, tags=tags)
    if archive:
        if archive.ambiguous:
            return name
        if ((archive.episode is not None and name.episode is not None and archive.episode != name.episode)
                or (archive.season is not None and season is not None and archive.season != season)):
            return replace(name, ambiguous=True)
        if season is None:
            season = archive.season
        if name.episode is None and archive.episode is not None:
            # 未標集數的字幕僅繼承單集壓縮檔本身的集數。
            name = replace(name, episode=archive.episode, stem=archive.stem, title=archive.title)
        name = replace(name, season=season, tags=name.tags or archive.tags)
    return name


def _check(cancel):
    if cancel is not None and (cancel() if callable(cancel) else cancel.is_set()):
        raise engine.Cancelled("已停止字幕配對。")


def _local(path):
    s = path.lstat()
    if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
        raise ValueError("已略過連結或重新解析點。")
    if not stat.S_ISREG(s.st_mode) and not stat.S_ISDIR(s.st_mode):
        raise ValueError("已略過特殊檔案。")
    return s


def _stamp(path):
    for directory in reversed(path.parents):
        _local(directory)
    s = _local(path)
    if not stat.S_ISREG(s.st_mode):
        raise ValueError("檔案已更換或移除。")
    return (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size)


def _files(paths, issues, cancel):
    """依序列出使用者指定的項目，重複拖入同一路徑只處理一次。"""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    seen = set()
    stack = [(Path(os.path.abspath(p)), True) for p in paths]
    while stack:
        _check(cancel)
        path, root = stack.pop()
        if path in seen:
            continue
        seen.add(path)
        if len(seen) > 100_000:
            raise engine.ArchiveError("資料夾超過十萬個項目，請改選單季或縮小範圍。")
        try:
            if root:
                for directory in reversed(path.parents):
                    _local(directory)
            s = _local(path)
            if stat.S_ISDIR(s.st_mode):
                stack.extend((f, False) for f in path.iterdir())
            elif path.suffix.casefold() in VIDEOS | SUBTITLES or engine.is_archive(path):
                yield _Item(path, (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size), size=s.st_size)
        except (OSError, ValueError) as exc:
            issues.append(Match(None, str(path), None, str(exc)))


def _archive_items(item, encoding, password, cancel):
    info = engine.inspect(item.path, encoding=encoding, password=password, cancel=cancel)
    members = [replace(item, member=e.name, size=e.size) for e in info.entries
               if not e.is_dir and not e.suspicious and PurePosixPath(e.name).suffix.casefold() in SUBTITLES
               and not e.name.startswith("__MACOSX/") and not PurePosixPath(e.name).name.startswith("._")]
    container = _container(item.path)
    if len(members) > 1 and container.episode is not None:
        # 同一包有不同集數，或包含數個不同、未編號的片名，就不能當單集包。
        names = [_describe(m) for m in members]
        if (any(n.ambiguous or n.episode not in (None, container.episode) for n in names)
                or len({n.title for n in names if n.episode is None and n.title}) > 1):
            container = replace(container, episode=None)
    for member in members:
        yield member, _describe(member, container)


class _Videos:
    def __init__(self):
        self.stems = defaultdict(list)
        self.episodes = defaultdict(list)

    def add(self, item):
        name = _parse(item.path.stem)
        parent = _parse(item.path.parent.name)
        if name.season is None and not parent.ambiguous:
            name = replace(name, season=parent.season)
        if not name.ambiguous:
            self.stems[name.stem].append((item, name))
            if name.episode is not None:
                self.episodes[name.episode].append((item, name))

    def find(self, sub):
        if sub.ambiguous:
            return None, "集數或季別有多種可能，請人工確認。"
        pool = self.stems.get(sub.stem, ())
        if not pool and sub.episode is not None:
            pool = self.episodes.get(sub.episode, ())
        if not pool:
            return None, "找不到同名或同集的影片。"
        matches = [(item, v) for item, v in pool
                   if sub.season is None or v.season is None or sub.season == v.season]
        if sub.season is not None:
            exact = [(item, v) for item, v in matches if v.season == sub.season]
            matches = exact or matches
        if sub.title:
            exact = [(item, v) for item, v in matches if v.title == sub.title]
            if exact:
                matches = exact
            elif len(matches) == 1 and matches[0][1].title:
                return None, "集數相同但片名不同，請人工確認。"
        if len(matches) == 1:
            return matches[0][0], ""
        return None, "同集有多部影片，請縮小配對範圍。" if matches else "季別不同，已略過。"


def _destination(video, tags, suffix):
    """輸出檔名只由本機影片檔名、已核准語系及字幕副檔名組成。"""
    if video.suffix.casefold() not in VIDEOS or suffix.casefold() not in SUBTITLES:
        raise ValueError("影片或字幕副檔名無效。")
    name = ".".join((video.stem, *tags)) + suffix.lower()
    if len(name.encode("utf-16-le")) > 510:
        raise ValueError("配對後的檔名太長。")
    return video.with_name(name)


def _pair(videos, item, name):
    if not 0 < item.size <= _LIMIT:
        return Match(None, item.display, None, "字幕內容為空或超過 64 MiB。")
    video, issue = videos.find(name)
    if issue:
        return Match(None, item.display, None, issue)
    try:
        target = _destination(video.path, name.tags, item.leaf.suffix)
    except ValueError as exc:
        return Match(video.path, item.display, None, str(exc))
    if os.path.lexists(target):
        issue = "字幕已在正確位置。" if not item.member and item.path == target else "目標已存在，保留原檔。"
    return Match(video.path, item.display, target, issue, item, video.stamp, name.tags)


def plan(paths, encoding="auto", password="", cancel=None) -> list[Match]:
    """列出預計配對與略過原因。規劃期間不解壓、不新增、也不保存密碼。"""
    rows, subtitles = [], []
    videos = _Videos()
    for item in _files(paths, rows, cancel):
        if item.path.suffix.casefold() in VIDEOS:
            videos.add(item)
        elif engine.is_archive(item.path):
            try:
                subtitles.extend(_archive_items(item, encoding, password, cancel))
            except engine.Cancelled:
                raise
            except (engine.ArchiveError, OSError, ValueError) as exc:
                rows.append(Match(None, item.display, None, str(exc)))
        else:
            subtitles.append((item, _describe(item)))
    for item, name in subtitles:
        _check(cancel)
        rows.append(_pair(videos, item, name))
    destinations = Counter(_key(r.target) for r in rows if not r.issue)
    rows = [replace(row, issue="多份字幕會使用同一檔名，請分開配對。")
            if not row.issue and destinations[_key(row.target)] > 1 else row for row in rows]
    return sorted(rows, key=lambda row: (bool(row.issue), _key(row.target or ""), _key(row.source)))


def _copy(match, encoding, password, cancel):
    item, video, target = match._item, match.video, match.target
    if not item or not video or target != _destination(video, match._tags, item.leaf.suffix):
        raise ValueError("配對資料已變更，請重新配對。")
    if os.path.lexists(target):
        raise ValueError("目標已存在，保留原檔。")
    if _stamp(video) != match._video_stamp or _stamp(item.path) != item.stamp:
        raise ValueError("影片或字幕來源已變更，請重新配對。")
    if item.member:
        data = engine.preview(item.path, item.member, encoding=encoding, password=password,
                              limit=_LIMIT, cancel=cancel)
    else:
        with item.path.open("rb") as stream:
            data = stream.read(item.size + 1)
    if not data or len(data) != item.size or _stamp(item.path) != item.stamp:
        raise ValueError("字幕來源已變更，請重新配對。")
    _check(cancel)
    # 同目錄交付，避免讀取失敗、寫入中斷或已有同名檔時留下半份字幕。
    with tempfile.NamedTemporaryFile(dir=video.parent, prefix=".satsuki-", suffix=".part",
                                     delete=False) as staging:
        temporary = Path(staging.name)
        try:
            staging.write(data)
            staging.close()
            _check(cancel)
            if _stamp(video) != match._video_stamp:
                raise ValueError("影片已變更，請重新配對。")
            if os.name == "nt":
                os.rename(temporary, target)  # Windows 同名時會失敗
            else:
                os.link(temporary, target)
        finally:
            staging.close()
            temporary.unlink(missing_ok=True)


def apply(matches, encoding="auto", password="", cancel=None) -> tuple[list[Path], list[str]]:
    """只套用確認的列。回傳新增的字幕路徑及錯誤或略過的說明。"""
    created, skipped = [], []
    for row in matches:
        try:
            _check(cancel)
            if row.issue:
                skipped.append(f"{row.source}　{row.issue}")
                continue
            _copy(row, encoding, password, cancel)
            created.append(row.target)
        except engine.Cancelled:
            skipped.append("已停止，先前完成的字幕仍保留。")
            break
        except (engine.ArchiveError, OSError, ValueError) as exc:
            skipped.append(f"{row.source}　{exc}")
    return created, skipped
