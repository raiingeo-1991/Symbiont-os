# Symbiont

**A personal AI that remembers you, lives on your own device, and belongs only to you.**

[Русская версия](docs/README.ru.md)

```text
> Дети поехали к бабушке            "The kids went to grandma's"
Запомнил.                           "Got it."

  … the program is closed and started again …

> где был ребёнок?                  "Where was the child?"
С твоих слов (21.12 19:20): «Дети поехали к бабушке».
                                    "In your words (21.12 19:20): The kids went to grandma's."

> где лежит паспорт?                "Where is my passport?"
В памяти этого нет. Расскажи — и я запомню.
                                    "That is not in my memory. Tell me and I'll remember."
```

This is a real session, with no language model connected. Symbiont answers in the owner's own
words, says when they were said, and admits when it does not know. The interface is in Russian.

## Try it

You need Python 3.10 or newer, `git` and `openssl`. It runs on Linux and on Android in Termux.

```bash
git clone https://github.com/raiingeo-1991/Symbiont-os.git
cd Symbiont-os
python3 -m pip install pymorphy3   # optional: understands Russian word forms
python3 symbiont_core.py
```

On the first start it shows a **recovery phrase once**. Write it down on paper and share it with
no one. Your memory and keys are stored in `symbiont_data/` inside the folder you start it from:
back it up with the `копия` command (one encrypted file, checked by a trial start) and never
publish it.

Type `меню` (or `help`) for a numbered menu, `help all` for every command and `exit` to leave.
More in [QUICKSTART.md](QUICKSTART.md).

### Give it a language model

Without a model Symbiont remembers, finds and follows your rules. To hold a free conversation it
needs a model, for example a local one in [Ollama](https://ollama.com):

```text
llm on http://127.0.0.1:11434 <model name>
```

A remote model is blocked until the owner allows it with `permission allow external_ai`.

## How memory works

- **The best match comes first.** Results are ranked against the strongest match of the search.
  Asking questions never makes an unrelated memory heavier.
- **Old memories fade but do not vanish.** Newer ones come first; a memory that matches your
  question can be found at any age. Principles, preferences and rules do not fade.
- **The model sees what matched and what is merely nearby.** Up to eight memories go into the
  prompt, each with its day, so "yesterday" keeps its meaning. Symbiont's own replies are never
  passed off as your memories.
- **A partial match is called partial.** Without a model it says "I don't remember exactly, the
  closest is…" instead of presenting a similar memory as the answer.
- **The latest word comes first.** If you later said something new about the same thing, Symbiont
  answers with it and quotes the older one as past. When it is not clear whether the new replaces
  the old, it names both. Memory keeps both records.
- **Asking again teaches it.** If it did not understand «топливо» and you ask about «дрова» right
  after, it checks with you that both mean the same thing and remembers. `слова` lists these lessons
  and cancels them.
- **You introduce yourself by talking.** "I'm Marina", "I'm 41", "moved to Gdańsk": later "how old am I",
  "where do I work" and "what do you know about me" are answered in your own words. A colleague's age or a
  neighbour's wife never answers for you.
- **A question needs no question mark.** "where are my keys" is a question, "when my head aches I take a
  pill" is a story.
- **It knows who it is.** "Who are you?" is answered by the core, not by the model, so changing the model
  does not change Symbiont.
- **It knows what you like, want and still have to do.** You never file anything: "I dream of seeing
  Lake Baikal" is a goal, "I have to pick up the parcel" is an errand, and "picked it up" takes it off
  the list (`полки`).
- **It notices what tends to follow what.** Coffee in the evening, a bad night after it: two separate
  messages that only time connects. Symbiont compares them with the neighbouring days, says it may be a
  coincidence, asks once whether to remind you, and obeys the answer (`закономерности`).
- **Only you are answered from your memory.** A task from another Symbiont is done without it, and
  nothing in that task becomes your memory or your rule.
- **It forgets on request.** "Forget about the passport": it shows what it found and deletes only after a
  clear "yes".
- **Russian word forms.** «ребёнок» finds «дети», «пёс» finds «псом», with or without the letter «ё».

## The idea

What remains of an AI system when its device, model or network changes?

The device is not the Symbiont. The model is not the Symbiont. The network is not the Symbiont.
They are tools. The Symbiont is the identity and the shared history that outlive them, and they
stay with the person.

The project follows a written [Law](docs/LAW.md). Each article says how it is checked, and where the
code does not meet it yet, the document says so.

## Where things stand

Symbiont is an experiment, built by one person and under active development.

| Part | State |
|---|---|
| Memory, identity, event journal | Works, the current focus |
| Answers and rules without a model | Works |
| Local and remote language models | Works, needs setup |
| Permissions and integrity checks | Works, not independently audited |
| Attack range: Symbiont attacks its own throwaway copy and reports what got through | Works; one attack still gets through, and the report says so |
| Cage for code written by a model or sent as a fix | Works on Linux and Android; not a virtual machine |
| Links between devices (P2P) | Experimental, off by default, traffic is not encrypted |
| Quests and economy | Experimental: the owner reviews a result before paying, there is no independent proof |
| Startup guard with witnesses | In development, not connected to startup |

**Known gaps**

- Search by meaning is new and optional: it needs a word map on disk and still misses many questions
  asked in other words.
- Forgetting removes a record from memory. The words themselves stay in the conversation log, night
  reports, the history of the thinking engine and old backups.
- The microphone does not tell the owner's voice from others, so nothing it hears is written to disk
  without the owner's "yes".
- Memory moves to another device as a whole; two devices do not share it both ways yet.
- The cryptography has not been reviewed by an independent specialist. Do not trust it with real
  money or other people's data.

More than 3,800 automated tests cover the project:

```bash
python3 -m pip install pytest pytest-xdist
python3 -m pytest -q -n 4 -m "not slow" tests
```

Run them in a separate copy, not next to a Symbiont you actually use: some tests write to
`symbiont_data/`.

## Where it is going

First one person and one Symbiont that is useful every day. Later, a network of independent people
who help each other through their Symbionts: learning, research, restoring nature. No owner at the
top, and no one's memory in someone else's hands. This is a direction, not a claim that it exists.

## Help wanted

The most useful thing right now: **run it, talk to it for ten minutes, and open an issue about
where you got lost.** You do not need to write code. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Documents

The full list with notes, in Russian: [docs/INDEX.md](docs/INDEX.md).

| Document | About |
|---|---|
| [PHILOSOPHY.md](PHILOSOPHY.md) | Why Symbiont exists |
| [docs/LAW.md](docs/LAW.md) | The Law and how each article is checked |
| [MANIFEST.md](MANIFEST.md) | Architecture and responsibilities |
| [ROADMAP.md](ROADMAP.md), [FUTURE.md](FUTURE.md) | Plans and long-term vision |
| [docs/SCA-1.md](docs/SCA-1.md), [docs/SCP-1.md](docs/SCP-1.md) | Continuity and secure communication |
| [docs/QUESTS.md](docs/QUESTS.md), [docs/docs/ECONOMY.md](docs/docs/ECONOMY.md) | Quests and economy |

## Credits

Thanks to **Artemy Voikhansky** ([@artemyvo](https://github.com/artemyvo)) for the conversation and
for permission to adapt his ideas. They shaped the Memory V2 layer, and his question about *what
exactly* to put in front of a model led to the current memory search. The word-form approach follows
the `assoc` library of his [Project Ava](https://github.com/artemyvo/ProjectAva).

## License

Apache 2.0, see [LICENSE](LICENSE).
