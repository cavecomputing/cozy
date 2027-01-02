# Prompts and memory

This guide explains what the AI is told with each message, and how you change
it.

Each time you send a message, Nanook sends the AI these parts, in this order:

1. Your **System** text, from **Settings → Prompt**.
2. The character: its description and personality, then its example messages.
3. The description of the selected [version of your persona](1-getting-started.md#keep-several-versions-of-one-persona).
   With several personas, each selected description appears under its persona's
   name. Version labels stay out of the prompt. The
   [preset type](#roleplay-and-story-presets) decides whether your personas are
   kept apart from the character or listed together with it.
4. The lorebook entries this chat brought up, then the character's scenario.
5. The chat's Author's Note, then its Auto Summary.
6. The chat messages, oldest first. With more than one persona in the chat, a
   roleplay preset starts each of your messages with the name of the persona who
   sent it.
7. Your **Post-History** text, from **Settings → Prompt**.

Nanook wraps each part in a labeled tag, so the AI can tell the parts apart. A
part with nothing in it is left out. You cannot change the order.

You do not have to change anything here to chat. Nanook's defaults work.

Go to the part you need:

- [The prompt](#the-prompt): the two texts you write.
- [Placeholders](#placeholders): codes such as `{{char}}` that Nanook fills in.
- [Author's Note](#authors-note): text the AI gets with every message in one
  chat.
- [Lorebooks](#lorebooks): facts the AI gets only when the chat mentions them.
- [The context meter](#the-context-meter): how much the AI can read, and what
  happens when a chat is longer than that.
- [Auto Summaries](#auto-summaries): a summary of the old messages the AI can
  no longer read.

## The prompt

The prompt is the set of instructions the AI gets with every message. You
write two pieces of text. Nanook adds the other parts in the list above.

Open **Settings → Prompt**. The page holds two texts, and the **System** /
**Post-History** switch at the top picks which one you see:

| Text | When it is sent | What to write in it |
|---|---|---|
| **System** | First, before everything else. | How the AI should tell the story. |
| **Post-History** | Last, after the chat, just before each reply. | A short reminder. It is the last thing the AI reads before it writes. |

Nanook comes with two ready-made presets, **NanoBear** and **NanoBear Story**.
A fresh install uses **NanoBear**.

### See what will be sent

On a computer, look below the page list in the Settings sidebar. On a phone,
the previews are in the **…** menu at the top right of each page, and **?**
opens Help.

- On **Prompt**, choose **Help** to see the whole layout.
- **Preview prompt** shows both of your texts in their tags, filled in for
  the open chat.
- On **API**, choose **Preview request** to see exactly what will be sent
  for the open chat.

### Presets

A preset is one saved pair of System and Post-History text, and its
[type](#roleplay-and-story-presets). The title at the
top of the Prompt page is the name of the preset in use. Click it to list your
other presets, and click one to switch to it.

The **…** button on the same line opens a menu of what you can do:

| Choice | What it does |
|---|---|
| **New** | Makes a copy of the preset in use, for you to edit. |
| **Rename** | Renames the preset in use. |
| **Import** | Loads a preset from a file. |
| **Export** | Saves the preset in use to a file. |
| **Delete** | Deletes the preset in use. |

Nanook comes with two presets:

- **NanoBear** is the default. It is ordinary roleplay: you play your persona
  and the AI plays the character and everyone else, in replies of about 150 to
  250 words.
- **NanoBear Story** is for reading a story you are not in. The AI treats your
  message as stage directions and writes the story. Its type is **Story**.

Both have an empty Post-History text.

A preset can have a version, such as **v4.0**, which the title and the list
show after the name. **New** and **Rename** ask for it in the **Version** box
beside the name. A version is two numbers with a dot between them, such as
`1.0` or `2.10`, and nothing else; leave the box empty for no version.

Nanook keeps the version on the end of the name: a space, a small `v`, then the
two numbers, as in `NanoBear v4.0`. Typing ` v4.0` at the end of a name does the
same as filling in the box. Any other ending, such as `v4`, `V4.0`, `v4.0b` or
`v4.0 (1)`, is not a version, and stays part of the name.

**Import** uses the file's own name: `NanoBear v4.0.json` becomes **NanoBear**
with the version **v4.0**. **Export** saves a file named the same way, without
the characters a file name cannot have, such as `:` and `?`. A preset file looks
like this:

```json
{
  "content": "The System text.",
  "post_history_content": "The Post-History text.",
  "type": "roleplay"
}
```

The `type` is `roleplay` or `story`. A file without one is imported as roleplay.

Two presets cannot have the same name, so a file whose name you already have is
not imported. Change the version in the file's name, such as to
`NanoBear v4.1.json`, and both stay in the list. An update to Nanook can add a
newer version of a bundled preset, and the older version stays.

Do not rename or delete **NanoBear** or **NanoBear Story**. Nanook puts the
bundled presets back each time it starts. To make your own version, open
the **…** menu, choose **New** and edit the copy.

### Roleplay and story presets

Use **Roleplay** when you play your persona yourself. Use **Story** when the AI
writes everyone, your persona included. To choose, open **Settings → Prompt** and
set **Preset type**, under the editor. It is saved with the preset.

The type changes how the AI is told about your persona:

| | Roleplay | Story |
|---|---|---|
| **Your persona** | Kept apart from the character, and described as the one you play. | Listed together with the character, as one more character. |
| **Several personas in the chat** | Each is described as one you play. | Each is one more character in the same list. |
| **Your messages, with several personas** | Each starts with the name of the persona who sent it. | Sent as you typed them, because they are directions and not something a persona says or does. |

With a roleplay preset, the AI gets the two apart, like this:

```
<character note="Who Mira is: background, looks and personality.">
Mira's description, personality and example messages.
</character>

<user note="Alice, the character the user plays.">
Alice's description.
</user>
```

With a story preset, it gets one list:

```
<characters note="The characters in this story: background, looks and personality.">
<character name="Mira">
Mira's description, personality and example messages.
</character>

<character name="Alice">
Alice's description.
</character>
</characters>
```

In both types `{{user}}` is the name of your persona. With several personas in
the chat, it is the one marked **Speaking**.

### Use character prompts

Some character cards include a system prompt or post-history instructions of
their own. By default Nanook does not send them. It sends yours.

To send the card's text instead, turn on **Use character prompts**, under the
editor. Then, while you chat with a character whose card has its own text:

- The card's system prompt replaces your **System** text.
- The card's post-history instructions replace your **Post-History** text.
- The editor shows the card's text, so you can see what is being sent. You cannot
  edit it there.

Your own text is not changed, and it is still used for every other character.

## Placeholders

A placeholder is a short code that Nanook replaces before the text is sent.

| You write | Nanook sends |
|---|---|
| `{{char}}` | The character's name. |
| `{{user}}` | Your persona's name. In a persona's own description, that persona's name. |
| `{{time}}` | The current time on your device. |
| `{{date}}` | The current date on your device. |
| `{{random:a,b,c}}` | One of the options, picked again each time. |

They work in the two prompt boxes, in character cards, in personas and in
lorebook entries.

Any other `{{...}}` code in a prompt box is removed and nothing is sent for it.

## Author's Note

The Author's Note is text that is sent to the AI with every message in one
chat. Use it for facts the AI must never forget: a rule, a goal, where the
scene is.

1. Open the chat.
2. Click the memory button, the brain at the left of the chat box. The memory
   panel opens.
3. Type in the **Author's Note** box.

The note is saved as you type. It belongs to the open chat only. A new chat
starts with an empty note.

The memory panel has two more parts, and both also belong to the open chat
only:

- **Active Lorebook** chooses the lorebook this chat uses. See
  [Lorebooks](#lorebooks).
- **Auto Summary** turns the summary on or off. See
  [Auto Summaries](#auto-summaries).

## Lorebooks

A lorebook is a list of facts about your story's world. The AI is sent a fact
only when the recent messages mention one of that fact's keywords. This keeps
background details out of the way until they matter.

Each chat uses one lorebook at a time, or none.

### Make a lorebook

1. Open **Settings → Lorebooks**.
2. Click **…** at the right end of the title line, then **New**. To load a
   SillyTavern lorebook file instead, choose **Import** there, and then a
   `.json` file. Once you have a lorebook, the title is its name, and clicking
   it lists the others.
3. Type a **Name**.
4. Click **Add entry**, the **+** beside the Entries title. A new entry appears at
   the top of the list.
5. In the entry's first box, the one that reads `key1, key2`, type the
   keywords with commas between them. For example: `tavern, barkeep, ale`.
6. In the large box under it, type the fact. This is the only part of an
   entry that is sent to the AI.
7. Click **Save**, next to the name.

Nothing on this page is saved until you click **Save**. If you leave with
unsaved changes, Nanook asks first.

To change a lorebook later, pick it from the list at the top of the page.

### Use a lorebook in a chat

1. Open the chat.
2. Click the memory button.
3. Under **Active Lorebook**, pick the book.

The choices are **None**, the character's own lorebook if its card has one,
and each lorebook you made. A new chat starts on the character's own lorebook
if it has one.

### How an entry is chosen

- Nanook checks the last 20 messages for keywords. **Scan depth** changes that
  number.
- A keyword matches a whole word only. The keyword `tavern` matches "the old
  tavern". It does not match "taverns".
- Capital letters do not matter, unless the entry's **Case-sensitive** box is
  checked.
- At most 20 entries are sent with one message. **Max entries** changes that
  number.

### Entry settings

| Setting | What it does |
|---|---|
| **Enabled** | Unchecked: the entry is skipped. It is not deleted. |
| **Always include** | Checked: the entry is sent with every message, and its keywords are ignored. |
| **Case-sensitive** | Checked: only the exact capital letters match. |
| **Require secondary keys** | Checked: the entry is used only when one keyword and one secondary keyword both appear. |
| **Secondary keys** | A second list of words. It does nothing unless **Require secondary keys** is checked. |
| **Insertion order** | A number, 100 by default. When several entries are sent, the lowest number goes first. |
| **Comment** | A note to yourself. It is never sent to the AI. |

### Where a lorebook is saved

**Saved in** on the Lorebooks page decides this. Changing it and clicking
**Save** moves the book. Chats that use the book keep using it.

- **Standalone:** saved in Nanook's database. Any chat can use it.
- **Embedded:** saved inside one character's card file. It travels with the
  card when you export or share it. Only that character's chats can use it. If
  chats with other characters use the book, Nanook says how many before it moves
  the book, because they will be left with no lorebook.

On **Lorebooks**, click **Help** in the Settings sidebar to open this guide
inside Nanook. On a phone, tap **?** at the top right.

## The context meter

The AI can only read a limited amount of text at once. That limit is the
context, and you set it as **Max context tokens** under **Settings → API**.
The context meter shows how much of it the next message will use.

- The numbers at the right, such as **5,647 / 65,536**, are tokens used and
  the limit. A token is about three quarters of a word.
- Each colored segment is one part of what is sent: your prompt, the
  character, your persona, lorebook entries, the Author's Note, the summary,
  the chat messages, what you are typing, and the room kept for the reply.
- Point at a segment, or tap it, to see its name and size.
- The label turns to a warning color at 70% full, and to the danger color at
  90%.

**When a chat no longer fits:** Nanook leaves out the oldest messages. Nothing
is deleted. They are still in the chat, but the AI does not see them. A line
labeled **Context window** appears in the chat above the oldest message the AI
still sees. To jump to that line, click the **Message history** segment of the
meter, or type `/jump`.

To make the AI remember what was left out, turn on
[Auto Summaries](#auto-summaries).

To hide or show the meter, type `/meter`, or use **Settings → General → Show
context token meter**.

## Auto Summaries

An Auto Summary is a short summary of the old messages that no longer fit in
the context. Nanook writes it by asking an AI model, and sends it with every
message, so the AI still knows what happened earlier in the story.

Auto Summary is off for a new chat. You turn it on for each chat that should
have one.

### Turn it on

1. Open the chat.
2. Click the memory button, the brain at the left of the chat box.
3. Turn on the **Auto Summary** switch.

Typing `/auto-summary on` in the chat box does the same. `/auto-summary off`
turns it off.

What happens next depends on the chat:

- **The whole chat still fits in the context.** Nothing is summarized yet. The
  panel says "No aged-out history yet". Nanook starts by itself when the oldest
  message no longer fits.
- **Some messages already do not fit.** Nanook summarizes all of them now. The
  panel shows the progress, such as "Summarizing… (batch 1/12)".

Summarizing sends your old chat messages to an AI server. With a paid
service, this costs money. With a model on your own computer, it takes time.

### What you see in the memory panel

While Auto Summary is on, the **Auto Summary** part of the memory panel shows:

- **A status line.** “Up to date · 24 messages processed · ≈ 310 / 6,553 tokens”
  means Nanook has processed the first 24 messages. Some earlier entries may
  already have rolled off. The token counts show the estimated summary size
  and its limit.
- **Story so far.** A list of entries, oldest first. Each entry is a few
  sentences about one stretch of the chat. The label at the end of an entry,
  such as "messages 1–12", says which messages it covers. An entry also
  notes how the characters' feelings toward each other changed in that
  stretch.

You cannot edit the summary. To write something the AI must always know, use
the [Author's Note](#authors-note).

### Choose the model that writes summaries

By default the summary is written by the same server and model you chat with.
You do not need to set anything.

To use a different model for summaries, for example a cheaper or faster one:

1. Open **Settings → Summaries**.
2. Under **Summarizer model**, fill in **Endpoint**, **API key** and
   **Model**.

To use another model on the same server, fill in only **Model**. A blank
endpoint or model uses the value from **Settings → API**.

A blank API key uses the main key only when the protocol, host and port
match the main endpoint. For a different server, enter its own key or leave
the field blank to send no key. Use the final endpoint URL. Nanook does not
follow redirects for summaries or the summarizer model list.

A small model is enough. It only has to write a few sentences.

### Stop a run

While a summary is being written, a **Stop** button (a square) appears next to
the **Auto Summary** switch. Click it when a long run takes more time than you
want to wait.

- Nanook summarizes in batches, and saves after each batch. Every batch that was
  already finished is kept.
- The request that was already sent to the summarizer is allowed to finish.
  The run stops after it.
- The messages that were not summarized yet are still in the chat. The status
  line says how many. Nanook continues with them the next time you send a
  message.

Stopping does not change your chat messages.

### Reset the summary

**Reset** (the circular arrows, next to the switch) deletes the summary and
writes it again from the chat's messages. Nanook asks before it does this.

Use it if you change **Max context tokens** and want to start over.

Editing or deleting a summarized message, or choosing a different version
with different text, removes its entry and later entries. Those entries used
the old story. Nanook keeps earlier complete entries and summarizes the rest
as needed before your next reply. This can add API costs.

The old summary is deleted when you confirm, and it cannot be brought back. If
you might want it back, [download a backup](6-running-nanook.md#back-up-and-restore)
first.

Resetting does not change your chat messages.

### If a summary update fails

A failed update never stops you from chatting.

- Each batch is tried twice. The status line says "retrying" during the
  second try. If the first answer was cut off, the second try allows it four
  times as many tokens, and at least 16,384. If the second try also fails, the
  run stops and the panel shows the error. The batches that were already
  finished are kept.
- Your message is still sent and you still get a reply. A warning says how
  many older messages that reply cannot see. Those messages are not lost. They
  are still in the chat, and the next update that succeeds summarizes them.
- After a failure, Nanook tries again in the background after every reply. The
  panel shows the error until a try succeeds.

If the error is "cut off by its completion token limit", see
[A summary run keeps failing](7-troubleshooting.md#a-summary-run-keeps-failing).

### How a summary is built

You do not need this part to use Auto Summaries. It explains the numbers.

**When Nanook summarizes.** Nothing is summarized while the whole chat fits in
the context. When the oldest messages no longer fit, Nanook summarizes them one
batch at a time.

If the prompt, latest message and space for the reply already exceed the
context limit, Nanook skips the update and warns you. Shorten the prompt or
message, or lower **Max response tokens**. Nanook still tries to send the reply
request, which your server may reject.

**How much Nanook summarizes.** Each entry covers up to six exchanges.
Your message and the character's reply count as one exchange. A message
on its own, such as a greeting, also counts as one.

Long replies can fill a batch sooner. Nanook aims for 4,000 tokens or 20% of
the space available for conversation, whichever is smaller. If the prompt,
character, lore, Author's Note, current summary and reply allowance leave
5,000 tokens for conversation, the target is 1,000 tokens.

Nanook starts with the oldest messages and keeps exchanges together when
practical. A message larger than the target gets its own entry. The newest
saved message stays in the conversation. If several batches fall outside
the window at once, Nanook saves them in order. Before sending, it checks
again in case the new summary has pushed more messages out.

**What a batch becomes.** Each batch adds one **Story so far** entry.
Nanook asks the summarizer to focus on what characters learn about each other,
how their feelings change and what actually happens. It also asks for a
small detail that gives an everyday scene its flavor.

Nanook asks for about 150 tokens and accepts up to 300. Both numbers shrink
when the summary has less room. If an entry exceeds the limit, Nanook asks
once more. If it is still too long, Nanook keeps the part that fits and says
so in the status line. Earlier entries keep their original wording.

**The size limit.** The summary may use at most 10% of **Max context
tokens**. When it is full, the oldest entries are deleted to make room for
new ones. An entry is never shortened to make it fit, with one exception: when
only one entry is left and it is still too long, it is cut short, and ends in
"…".

So the summary remembers the recent past, not the whole chat. For anything the
AI must always know, use the [Author's Note](#authors-note). It is sent word
for word with every message and is never deleted.

To change the 10%, set **Size cap** in the **Behavior** card in **Settings →
Summaries**.

**While an update is running.** If you send a message while a summary update
is running, Nanook waits for the update before it asks for the reply. This way
the reply can see the summary of the messages that no longer fit.

**Models that think before they answer.** Each summary request may use as many
tokens as **Max response tokens** in **Settings → API**. A thinking model
spends part of that on thinking before it writes the summary. If the summary
is cut off, Nanook asks again at once and allows four times as many tokens, and
at least 16,384. Only when that answer is cut off too does the run fail. Then
choose a model that does not think as the summarizer model, or raise **Max
response tokens**.

### Branches

A [branch](2-using-nanook.md#branch-a-chat) keeps the summary of the chat it was
made from, and Auto Summary stays on in it.

- If you branch at a reply that is newer than everything in the summary, the
  branch gets the whole summary.
- If you branch at a reply that the summary already covers, the branch gets
  only the entries for the messages before that reply.

### Limits

- How good the summary is depends on the model that writes it.
- The summary holds the recent past only. Old entries are deleted when it is
  full.
- The summary uses part of the context, so a little less of the chat itself
  fits.
- Changing an old message can require several batches to update the summary.

---

**Next:** [Sampler settings](5-sampler-settings.md) explains the numbers that
control how the AI chooses its words.

Back to the [list of all guides](../README.md#documentation).
