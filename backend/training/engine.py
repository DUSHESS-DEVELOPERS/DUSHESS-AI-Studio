import re
import shutil
from array import array
from dataclasses import dataclass, field, replace
from math import cos, isfinite, pi
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Condition
from time import perf_counter
from typing import NotRequired, Protocol, TypedDict, override

import torch
import torch.nn as nn
from torch.optim import AdamW
from torch.utils.data import DataLoader, Dataset

from backend.config import MODEL as MODEL_PATH
from backend.training.dataset import SPECIAL, Corpus


class SimpleTokenizer:
    def __init__(self):
        self.token2int: dict[str, int] = {}
        self.int2token: dict[int, str] = {}
        self.vocab_size = 0
        self.unk_token = "<UNK>"
        self.user_token = "<USER>"
        self.bot_token = "<BOT>"
        self.end_token = "<END>"
        self.special_tokens = [
            self.unk_token,
            self.user_token,
            self.bot_token,
            self.end_token,
        ]

    def encode(self, text: str) -> list[int]:
        tokens = re.findall(r"<\w+>|\w+|\s+|[^\w\s]", text)
        return [
            self.token2int.get(tok, self.token2int[self.unk_token]) for tok in tokens
        ]


class MiniGPT(nn.Module):
    """
    Decoder-only Трансформер (Архитектура как у ChatGPT).
    Работает через механизм Self-Attention. Никаких скрытых состояний (hidden state).
    """

    def __init__(
        self,
        vocab_size: int,
        d_model: int,
        n_heads: int,
        num_layers: int,
        max_seq_len: int,
    ):
        super(MiniGPT, self).__init__()
        self.d_model = d_model
        self.max_seq_len = max_seq_len

        # 1. Эмбеддинги токенов (смысл слова)
        self.token_emb = nn.Embedding(vocab_size, d_model)

        # 2. Эмбеддинги позиций (Трансформер видит все слова сразу, ему нужно знать их порядок 1, 2, 3...)
        self.pos_emb = nn.Embedding(max_seq_len, d_model)

        # 3. Трансформерный блок (Self-Attention)
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=n_heads,
            dim_feedforward=d_model * 4,
            dropout=0.1,
            batch_first=True,
        )
        self.transformer = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)

        # 4. Выходной слой для предсказания слов
        self.fc_out = nn.Linear(d_model, vocab_size)

    @override
    def forward(
        self,
        x: torch.Tensor,
        mask_targets: torch.Tensor | None = None,
        last: bool = False,
    ) -> torch.Tensor:
        batch_size, seq_len = x.size()

        # Генерируем индексы позиций (0, 1, 2... seq_len-1)
        positions = (
            torch.arange(0, seq_len, device=x.device)
            .unsqueeze(0)
            .expand(batch_size, seq_len)
        )

        # Складываем смысл слова + его позицию в предложении
        x = self.token_emb(x) + self.pos_emb(positions)

        # Создаем "Каузальную маску".
        # Она запрещает Трансформеру "подглядывать" в будущие слова при предсказании.
        mask = nn.Transformer.generate_square_subsequent_mask(seq_len, device=x.device)

        # Прогоняем через Self-Attention
        out = self.transformer(x, mask=mask, is_causal=True)

        # Не строим огромную матрицу логитов для паддинга и вопроса.
        if mask_targets is not None:
            out = out[mask_targets]
        elif last:
            out = out[:, -1:]
        return self.fc_out(out)


Sample = tuple[torch.Tensor, torch.Tensor]


class TokenDataset(Dataset[Sample]):
    """Окна с перекрытием. Каждая целевая позиция учитывается один раз."""

    def __init__(self, records: list[array[int]], width: int, bot_id: int | None):
        self.width = width
        self.windows: list[tuple[array[int], int, int]] = []
        for ids in records:
            # В режиме диалога оцениваем только ответ, включая маркер конца.
            first = ids.index(bot_id) + 1 if bot_id is not None and bot_id in ids else 1
            while first < len(ids):
                end = min(len(ids), max(width + 1, first + max(1, width // 2)))
                self.windows.append((ids, first, end))
                first = end

    def __len__(self) -> int:
        return len(self.windows)

    @override
    def __getitem__(self, idx: int) -> Sample:
        ids, first, end = self.windows[idx]
        start = max(0, end - self.width - 1)
        pad = self.width - (end - start - 1)
        x = list(ids[start : end - 1]) + [0] * pad
        y = [-100] * (first - start - 1) + list(ids[first:end]) + [-100] * pad
        return torch.tensor(x, dtype=torch.long), torch.tensor(y, dtype=torch.long)


device = torch.device("cuda" if torch.cuda.is_available() else "cpu")


class Checkpoint(TypedDict):
    state_dict: dict[str, torch.Tensor]
    token2int: dict[str, int]
    int2token: dict[int, str]
    vocab_size: int
    d_model: int
    n_heads: int
    num_layers: int
    max_seq_len: int
    qa_mode: bool
    replay: NotRequired[list[list[int]]]
    generation: NotRequired[int]
    source: NotRequired[str]
    saved_epoch: NotRequired[int]


class TrainingOptimizer(Protocol):
    def step(self) -> object: ...


def update_weights(optimizer: TrainingOptimizer) -> None:
    optimizer.step()


@dataclass(frozen=True)
class Plan:
    epochs: int
    dim: int
    heads: int
    layers: int
    width: int
    batch: int
    rate: float
    validate: bool
    name: str
    resume: bool = True


LossPoint = tuple[int, float | None, float | None, float | None]


@dataclass
class Stats:
    phase: str = "setup"
    epoch: int = 0
    step: int = 0
    steps: int = 0
    completed: int = 0
    total: int = 0
    tokens: int = 0
    elapsed: float = 0
    rate: float = 0
    loss: float | None = None
    average: float | None = None
    validation: float | None = None
    gradient: float | None = None
    accuracy: float | None = None
    best: float | None = None
    best_epoch: int = 0
    parameters: int = 0
    error: str = ""
    baseline: float | None = None
    old_before: float | None = None
    old_after: float | None = None
    replay_count: int = 0
    added: int = 0
    generation: int = 1
    curve: list[LossPoint] = field(default_factory=list[LossPoint])
    smoothed: float | None = None
    has_validation: bool = False
    history: list[tuple[int, float, float | None]] = field(
        default_factory=list[tuple[int, float, float | None]]
    )


FINISHED = {"done", "early", "failed", "stopped", "retained"}


def read_checkpoint(path: Path) -> Checkpoint:
    checkpoint: Checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    vocab = checkpoint["token2int"]
    if (
        len(vocab) != checkpoint["vocab_size"]
        or set(vocab.values()) != set(range(len(vocab)))
        or checkpoint["int2token"] != {i: token for token, i in vocab.items()}
        or any(vocab.get(t) != i for i, t in enumerate(SPECIAL))
    ):
        raise ValueError("Incompatible vocabulary")
    checkpoint.setdefault("qa_mode", True)
    return checkpoint


def merge_vocab(old: dict[str, int], new: dict[str, int]) -> dict[str, int]:
    merged = old.copy()
    for token in new:
        if token not in merged:
            merged[token] = len(merged)
    if len(merged) > 65_536:
        raise ValueError("Vocabulary exceeds 65536 entries. Choose a smaller dataset.")
    return merged


def extend_model(old: Checkpoint, size: int) -> MiniGPT:
    model = MiniGPT(
        size, old["d_model"], old["n_heads"], old["num_layers"], old["max_seq_len"]
    )
    state = model.state_dict()
    count = old["vocab_size"]
    for key in ("token_emb.weight", "fc_out.weight", "fc_out.bias"):
        if old["state_dict"][key].shape != state[key][:count].shape:
            raise ValueError(f"Invalid tensor: {key}")
        state[key][:count].copy_(old["state_dict"][key])
    state["fc_out.bias"][count:].fill_(-4.0)
    model.load_state_dict(
        {
            **old["state_dict"],
            **{
                k: state[k]
                for k in ("token_emb.weight", "fc_out.weight", "fc_out.bias")
            },
        }
    )
    return model


def memory_sample(records: list[array[int]], n: int, rng: Random) -> list[array[int]]:
    result: list[array[int]] = []
    for ids in rng.sample(records, min(n, len(records))):
        if len(ids) <= 512:
            result.append(ids)
        elif 2 in ids:
            bot = ids.index(2)
            result.append(ids[max(0, bot - 191) : bot + 321])
        else:
            offset = rng.randrange(len(ids) - 511)
            result.append(ids[offset : offset + 512])
    return result


class Cancelled(Exception):
    pass


class Run:
    def __init__(self, plan: Plan, path: Path = MODEL_PATH):
        self.plan = plan
        self.path = path
        self.lock = Condition()
        self.stats = Stats()
        self.pause = False
        self.cancel = False
        self.origin = perf_counter()

    def snapshot(self) -> Stats:
        with self.lock:
            s = self.stats
            elapsed = (
                s.elapsed
                if s.phase in FINISHED or s.phase == "paused"
                else perf_counter() - self.origin
            )
            return replace(
                s, elapsed=elapsed, curve=s.curve.copy(), history=s.history.copy()
            )

    def control(self, action: str) -> None:
        with self.lock:
            if self.stats.phase in FINISHED or self.stats.phase == "publishing":
                return
            self.pause = action == "pause"
            if action == "stop":
                self.cancel = True
            self.lock.notify_all()

    def boundary(self, phase: str) -> None:
        with self.lock:
            if self.pause and not self.cancel:
                start = perf_counter()
                self.stats.phase = "paused"
                self.stats.elapsed = start - self.origin
                self.lock.wait_for(lambda: not self.pause or self.cancel)
                self.origin += perf_counter() - start
            if self.cancel:
                raise Cancelled
            self.stats.phase = phase

    def execute(self, data: Corpus) -> None:
        try:
            outcome = self.fit(data)
        except Cancelled:
            outcome = "stopped"
        except Exception as exc:
            with self.lock:
                self.stats.error = f"{type(exc).__name__}: {exc}"
            outcome = "failed"
        with self.lock:
            self.stats.elapsed = perf_counter() - self.origin
            self.stats.phase = outcome

    def measure(self, model: MiniGPT, batches: DataLoader[Sample]) -> float:
        model.eval()
        criterion = nn.CrossEntropyLoss(reduction="sum")
        total = 0.0
        count = 0
        with torch.inference_mode():
            for x, y in batches:
                self.boundary("checking")
                targets: torch.Tensor = y.to(device)
                mask = targets != -100
                logits: torch.Tensor = model(x.to(device), mask_targets=mask)
                total += float(criterion(logits, targets[mask]).item())
                count += int(mask.sum().item())
        if not count or not isfinite(total):
            raise ValueError("Invalid control loss")
        return total / count

    def fit(self, data: Corpus) -> str:
        p, s = self.plan, self.stats
        self.boundary("setup")
        revision = self.path.stat().st_mtime_ns if self.path.exists() else None
        old = read_checkpoint(self.path) if p.resume and revision is not None else None
        samples, validation = data.samples, list[array[int]]()
        replay: list[array[int]] = []
        vocab = data.vocab
        qa = data.qa
        old_size = 0
        if old is not None:
            p = replace(
                p,
                dim=old["d_model"],
                heads=old["n_heads"],
                layers=old["num_layers"],
                width=old["max_seq_len"],
            )
            old_size = old["vocab_size"]
            vocab = merge_vocab(old["token2int"], data.vocab)
            qa = qa or old["qa_mode"]
            lookup = [0] * len(data.vocab)
            for token, idx in data.vocab.items():
                lookup[idx] = vocab[token]
            samples = list[array[int]]()
            for index, ids in enumerate(data.samples):
                if index % 128 == 0:
                    self.boundary("setup")
                samples.append(array("H", map(lookup.__getitem__, ids)))
            replay = [array("H", row) for row in old.get("replay", [])]
            model = extend_model(old, len(vocab))
            s.generation = old.get("generation", 1) + 1
            s.added = len(vocab) - old_size
            del old
        else:
            model = MiniGPT(len(vocab), p.dim, p.heads, p.layers, p.width)
        model.to(device)
        rng = Random(100 + s.generation)
        if p.validate:
            if len(samples) >= 10:
                split = len(samples) - len(samples) // 10
                samples, validation = samples[:split], samples[split:]
            elif not data.qa and len(samples) == 1 and len(samples[0]) >= 20:
                ids = samples[0]
                split = len(ids) - len(ids) // 10
                samples, validation = [ids[:split]], [ids[split:]]
        width = min(p.width, max(map(len, samples + validation + replay)) - 1)
        bot = vocab["<BOT>"] if qa else None
        batch = min(p.batch, max(1, 8_000_000 // (width * len(vocab))))
        self.plan = replace(p, batch=batch)

        def loader(rows: list[array[int]], shuffle: bool = False) -> DataLoader[Sample]:
            return DataLoader(
                TokenDataset(rows, width, bot), batch_size=batch, shuffle=shuffle
            )

        probe = (
            loader(memory_sample(samples, 12, rng))
            if not validation and old_size
            else None
        )
        retention = loader(memory_sample(replay, 12, rng)) if replay else None
        kept = memory_sample(replay, 96, rng) + memory_sample(samples, 128, rng)
        memory = rng.sample(kept, min(len(kept), 128))
        train_rows = samples.copy()
        if replay:
            n = min(2048, max(1, len(samples) // 4))
            train_rows.extend(rng.choices(replay, k=n))
            s.replay_count = n
        train = loader(train_rows, True)
        valid = loader(validation)
        self.boundary("setup")
        optimizer = AdamW(model.parameters(), lr=p.rate, weight_decay=0.01)
        criterion = nn.CrossEntropyLoss()
        train_steps = p.epochs * len(train)
        warm = min(1000, train_steps // 20)
        with self.lock:
            s.total = p.epochs * (len(train) + len(valid))
            s.has_validation = len(valid) > 0
            s.parameters = sum(param.numel() for param in model.parameters())
        checkpoint: Checkpoint = {
            "qa_mode": qa,
            "state_dict": {},
            "token2int": vocab,
            "generation": s.generation,
            "source": p.name,
            "replay": [list(row) for row in memory],
            "int2token": {i: word for word, i in vocab.items()},
            "vocab_size": len(vocab),
            "d_model": p.dim,
            "n_heads": p.heads,
            "num_layers": p.layers,
            "max_seq_len": p.width,
        }
        if old_size:
            s.baseline = self.measure(model, probe if probe is not None else valid)
            if retention is not None:
                s.old_before = self.measure(model, retention)
        outcome = "done"
        with TemporaryDirectory(dir=self.path.parent) as folder:
            best_file = Path(folder) / "best.pth"
            for epoch in range(1, p.epochs + 1):
                with self.lock:
                    s.epoch, s.validation, s.step = epoch, None, 0
                    s.average = None
                train_loss = 0.0
                for training, batches in ((True, train), (False, valid)):
                    if not len(batches):
                        continue
                    model.train(training)
                    total = count = correct = 0
                    for step, (x, y) in enumerate(batches, 1):
                        self.boundary("train" if training else "valid")
                        grad = None
                        if training:
                            n = (epoch - 1) * len(train) + step
                            frac = (n - warm - 1) / max(1, train_steps - warm - 1)
                            factor = (
                                n / warm if n <= warm else 0.55 + 0.45 * cos(pi * frac)
                            )
                            for group in optimizer.param_groups:
                                group["lr"] = p.rate * factor
                            model.zero_grad(set_to_none=True)
                        with torch.set_grad_enabled(training):
                            targets: torch.Tensor = y.to(device)
                            mask = targets != -100
                            targets = targets[mask]
                            logits: torch.Tensor = model(
                                x.to(device), mask_targets=mask
                            )
                            loss: torch.Tensor = criterion(logits, targets)
                            value = float(loss.item())
                            if not isfinite(value):
                                raise ValueError("Non-finite loss")
                            if training:
                                torch.autograd.backward(loss)
                                grad = float(
                                    nn.utils.clip_grad_norm_(
                                        model.parameters(), 1.0, error_if_nonfinite=True
                                    )
                                )
                                update_weights(optimizer)
                        size = targets.numel()
                        total += value * size
                        count += size
                        correct += int(
                            (logits.detach().argmax(-1) == targets).sum().item()
                        )
                        del logits, loss
                        with self.lock:
                            s.step, s.steps = step, len(batches)
                            s.completed += 1
                            if training:
                                s.rate = float(optimizer.param_groups[0]["lr"])
                                s.gradient = grad
                                s.tokens += size
                                s.accuracy = correct / count
                                s.loss = value
                                s.average = train_loss = total / count
                                s.smoothed = (
                                    value
                                    if s.smoothed is None
                                    else 0.85 * s.smoothed + 0.15 * value
                                )
                                s.curve.append((s.completed, value, s.smoothed, None))
                            else:
                                s.validation = total / count
                                s.curve.append((s.completed, None, None, s.validation))
                            if len(s.curve) > 160:
                                s.curve.pop(0)
                self.boundary("saving")
                score = train_loss if s.validation is None else s.validation
                if probe is not None:
                    score = self.measure(model, probe)
                previous = (
                    self.measure(model, retention) if retention is not None else None
                )
                improved = s.baseline is None or score < s.baseline
                stable = s.old_before is None or (
                    previous is not None and previous <= s.old_before + 0.05
                )
                with self.lock:
                    s.history.append((epoch, train_loss, s.validation))
                if improved and stable and (s.best is None or score < s.best):
                    checkpoint["saved_epoch"] = epoch
                    checkpoint["state_dict"] = model.state_dict()
                    torch.save(checkpoint, best_file)
                    with self.lock:
                        s.best, s.best_epoch = score, epoch
                        s.old_after = previous
                elif len(valid) and epoch - s.best_epoch >= 4:
                    outcome = "early"
                    break
            self.boundary("publishing")
            if s.best_epoch == 0:
                return "retained"
            if revision != (
                self.path.stat().st_mtime_ns if self.path.exists() else None
            ):
                raise RuntimeError(
                    "The active model changed during training. No files replaced."
                )
            if self.path.exists():
                backup = Path(folder) / "previous.pth"
                shutil.copyfile(self.path, backup)
                backup.replace(self.path.with_suffix(".previous.pth"))
            best_file.replace(self.path)
        return outcome
