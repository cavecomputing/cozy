# Using Nanook

This guide explains what you can do in a chat: send messages, get a different
reply, edit and delete messages, branch a story, and keep several chats with
one character.

It assumes Nanook is connected to an AI server and you have a character to talk
to. If not, do [Getting started](1-getting-started.md) first.

Go to the part you need:

- [The chat screen](#the-chat-screen)
- [Send a message](#send-a-message)
- [Get a different reply (swipes)](#get-a-different-reply-swipes)
- [Edit, copy or delete a message](#edit-copy-or-delete-a-message)
- [Branch a chat](#branch-a-chat)
- [Manage a character's chats](#manage-a-characters-chats)
- [Slash commands](#slash-commands)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [On a phone or tablet](#on-a-phone-or-tablet)

## The chat screen

The other sections use these names for the parts of the screen.

| Part | Where it is | What it is for |
|---|---|---|
| Sidebar | The left column. On a phone it is hidden until you swipe right. | Your characters. Click one to open your latest chat with it. |
| Persona card | The bottom of the sidebar, showing your persona's name. | Click it to [choose a speaker, add participants or edit a persona](1-getting-started.md#4-set-up-your-persona). |
| **Settings** button | Under the persona card. On a phone it is the round gear button beside it. | Opens Settings. |
| Sidebar button | Beside **Settings**, a box with a bar down its left side. On a computer only. | Hides the sidebar, so the chat has the whole window. While the sidebar is hidden, the same button sits at the left end of the chat box, and clicking it brings the sidebar back. |
| Chat | The large area. | The messages. Yours are in a box on the right. The character's are plain text on the left. |
| Context meter | The thin colored bar above the chat box. | Shows how full the AI's memory is. See [The context meter](4-prompts-and-memory.md#the-context-meter). |
| Chat box | The bottom of the screen. | Where you type. |
| Chats button | Left end of the chat box, a speech bubble. | Opens the chats panel: every chat you have with this character. |
| Memory button | Next to the chats button, a brain. | Opens the memory panel: Author's Note, lorebook and Auto Summary for this chat. See [Prompts and memory](4-prompts-and-memory.md). |
| **Send** button | Right end of the chat box. | Sends your message. |

On a computer, click **Back to chat** at the top of the Settings sidebar to
return to the chat. Below the page list, Nanook shows the actions for the open
page. For example, **API** has **Test connection**, **Preview request** and
**Help**.

Under **Settings → General → Appearance**, choose **Chat text size** to change
the size of messages without resizing the rest of Nanook. Medium is the default.
This browser remembers the size, theme and **Send with Enter** choice separately
from your other browsers.

## Send a message

1. Type in the chat box.
2. On a computer, press **Enter**. On a phone or tablet, tap **Send**.

The reply appears a few words at a time.

On a computer, turn off **Settings → General → Chat → Send with Enter** to
start a new line with **Enter**. Press **⌘+Enter** on Mac or **Ctrl+Enter** on
Windows or Linux to send, or click **Send**. This only changes typing messages.
**Enter** still runs slash commands and saves edits.

To start a new line without sending, press **Shift+Enter** on a computer. On a
phone or tablet, the keyboard's Enter key always starts a new line.

**To stop a reply early:** while a reply is being written, the **Send** button
becomes a **Stop** button. Click it. Nanook keeps the part of the reply that had
already arrived, and closes its request to the AI, even if no words had arrived
yet.

**To get a reply without writing anything:** click **Send** while the chat box
is empty. The character writes the next message. Your side adds nothing.

**Replies finish without you.** Once a message is sent, the Nanook server writes
the reply and saves it to the chat. You do not need to keep the page open:

- You can lock your phone, switch to another chat, or close the page. The
  reply is in the chat when you come back. If it is still being written, you
  see the text written so far and the rest as it arrives. If the connection
  drops, leave the chat open. Nanook reconnects automatically. You do not need
  to send the message again.
- When [Auto Summaries](4-prompts-and-memory.md#auto-summaries) is updating the chat's memory as you send, the reply
  waits for that update, and the page does the waiting. Locking your phone
  pauses it until you come back. If the page was closed meanwhile, your
  message is back in the chat box, not sent.
- A second device that opens the same chat sees the same reply arrive.
- If another device changed the chat and this page does not show that yet, Nanook
  sends nothing. It loads the latest messages, puts your text back in the chat
  box and says so. Read what is new, then click **Retry** or **Send**.
- In a browser, the tab shows the open character's name. A dot in front of the
  name means a reply finished while you were on another tab.
- Only **Stop** ends a reply early.
- If the reply failed while you were away, the chat says why when you come
  back, with a **Retry** button.
- If the Nanook server restarts while writing a reply, your sent message stays
  in the chat. Nanook reports the interruption. Click **Retry** to start a new reply.

**If a reply fails:** an error appears with a **Retry** button. **Retry** asks
again for the same reply, so you do not need to send your message twice. See
[Connection test fails](7-troubleshooting.md#connection-test-fails) for what the
errors mean.

## Get a different reply (swipes)

A swipe is another version of the same reply. Each reply can have many swipes.
You choose which one is shown, and the one shown is the one the AI sees as the
story from then on.

A reply's buttons are under its last line. The newest reply always shows them;
point at an older one to see its own. On a phone, press and hold an older reply.

- **To ask for a new version:** on the newest reply, click the right arrow
  (**→**). The new version is added as a new swipe, and the old ones are kept.
- **To move between versions:** click the left arrow and the right arrow. The
  counter between them, such as **2/3**, means you are on swipe 2 of 3.

Only the newest reply can get a new version. On an older reply you can still
move between the swipes it already has.

A character's first message works the same way, with one difference. Its
swipes are the card's alternate greetings, so you can move between them, but
you cannot generate a new one.

## Edit, copy or delete a message

Point at a message to see its buttons, under its last line. On a phone, press
and hold the message. They work on your own messages and on the character's.

| Button | What it does |
|---|---|
| **Copy** | Copies the message's text. |
| **Edit** | Lets you change the text in place. Press **Enter** or click the check mark to save. Press **Esc** or click the **✕** to cancel. On a phone, use the two buttons. |
| **Fork** | Only on the character's replies. See [Branch a chat](#branch-a-chat). |
| **Delete** | Deletes this one message, after asking. If the message has swipes, all of them are deleted. Messages before and after it stay. Hold **Shift** while you click to skip the question. |
| **Back to start** (**↑**) | Only on a message taller than the screen. Scrolls up to where the message starts. On a reply it sits at the right end of the row, and on your own message at the left end. |

Editing a reply changes what the AI sees from then on. Deleting cannot be
undone.

The row also shows the message's size in tokens. On a reply this is the count
the model's API reported, thinking included, so it is the number that **Max
response tokens** in **Settings → API** has to leave room for. Your own
messages, greetings, imported chats, replies stopped early, edited replies, and
replies from providers that report no count show Nanook's estimate instead,
marked **≈**, such as **≈ 21 tokens**. On a phone the row shows the number
alone, such as **≈ 21**, to keep the row on one line.

## Branch a chat

A branch is a copy of a chat up to one reply, which you can then continue in a
different direction. The original chat does not change.

1. Point at the reply where the story should split.
2. Click **Fork**, the button with the branching arrows.

Nanook copies every message up to and including that reply into a new chat, and
opens the new chat. The branch starts with the speaker, participants and
versions selected when you click **Fork**, even if you branch from an older
reply. Changing those selections in the branch leaves the original chat alone.

Both chats now show a small pill under that reply, such as **2/2**. It means
"this is branch 2 of 2 at this reply".

- Click the pill to open the next branch. The reply stays in the same place on
  screen, so you can compare how each branch continued.
- Fork the same reply again to add a third branch.

A branch is an ordinary chat. It is in the chats panel, where the line under
its name says which chat it came from. Rename or delete it like any other
chat. If you delete the original chat, the pill disappears from its branches.

If the chat uses Auto Summary, the branch keeps its memory. See
[Branches](4-prompts-and-memory.md#branches) in Prompts and memory.

## Manage a character's chats

You can have any number of chats with one character. Click the chats button
(the speech bubble at the left of the chat box) to open the chats panel.

| To do this | Do this |
|---|---|
| Start a new chat | Click **+** at the top of the panel, or type `/new`. |
| Open another chat | Click its name in the list. The newest is at the top. |
| Rename a chat | Point at the chat, click **⋯**, then **Rename**. Or type `/rename` for the open chat. |
| Save a chat to a file | Click **⋯**, then **Export**. Or type `/export` for the open chat. You get a `.jsonl` file. |
| Load a chat from a file | Click the import button, next to **+**, and choose a `.jsonl` file. It is added as a new chat with this character. |
| Delete a chat | Click **⋯**, then **Delete**. This cannot be undone. |

A chat is named after the date and time it was started until you rename it.
Under each name, the list says how long ago the chat was last used.

Nanook remembers the chat you were last in with each character. Clicking a
character opens that chat, on any device.

## Slash commands

A slash command is a line you type in the chat box that starts with `/`. It
runs an action. It is not sent to the AI.

1. Type `/` in the chat box. A list of commands opens.
2. Keep typing to narrow the list, or use the **↑** and **↓** keys.
3. Press **Tab** to fill in the highlighted command without running it.
4. Press **Enter** to run it.

After a command that takes a name, type a space, and Nanook lists the names. The
start of a name is enough when only one name fits. For example, `/pe` **Tab**
`al` **Tab** leaves `/persona Alice`, ready for **Enter**.

| Command | What it does |
|---|---|
| `/retry` | Asks for a new version of the last reply. The same as **→** on its last swipe. |
| `/new` | Starts a new chat with this character. |
| `/rename` | Renames the open chat. |
| `/export` | Saves the open chat to a file. |
| `/jump` | Scrolls to the **Context window** line, which marks the oldest message the AI still sees. See [The context meter](4-prompts-and-memory.md#the-context-meter). |
| `/meter` | Hides or shows the context meter. |
| `/sidebar` | Hides or shows the sidebar on a computer, as the sidebar button does. |
| `/context <tokens>` | Sets **Max context tokens**. `/context 16k` means 16384. With no number, it shows the current value. |
| `/auto-summary on` or `off` | Turns Auto Summary on or off for the open chat. With neither word, it switches it. |
| `/prompt <name>` | Switches the prompt preset. Typed without its version, the name picks the newest version: `/prompt NanoBear` picks the newest **NanoBear**, and `/prompt NanoBear v4.0` picks that one. |
| `/api <name>` | Switches the API preset. |
| `/persona <name>` | Switches speakers. For a persona with [several versions](1-getting-started.md#keep-several-versions-of-one-persona), `/persona Alice` uses the version shown in the menu. `/persona Alice Fantasy` makes Alice the speaker using her Fantasy version. |
| `/persona +<name>` | Adds another participant without changing the speaker. If Alice is already a participant, `/persona +Alice Fantasy` switches her version. |
| `/persona -<name>` | Removes a participant. To remove the speaker, switch speakers first. |
| `/char <name>` | Opens your latest chat with that character. |
| `/settings` | Opens Settings. `/settings api` opens one page of it. |

`/prompt`, `/api`, `/persona` and `/char` typed with no name show which one is
active and which are available.

## Keyboard shortcuts

These work on a computer.

| Key | Where | What it does |
|---|---|---|
| **Enter** | Chat box | Sends the message by default. |
| **⌘+Enter** or **Ctrl+Enter** | Chat box | Sends even when **Send with Enter** is off. |
| **Shift+Enter** | Chat box | Starts a new line. |
| **↑** | Chat box, empty | Opens your last message for editing. |
| **↓** | Chat box, empty | Opens the last reply for editing. |
| **←** and **→** | Chat box, empty | Move through the swipes of the newest reply. **→** on the last swipe asks for a new one. If your own message is the newest, **→** asks for a reply. |
| **/** | Anywhere outside a text box | Puts the cursor in the chat box. The slash is not typed. |
| **Enter** | While editing a message | Saves the edit. |
| **Esc** | While editing a message | Cancels the edit. |
| **Tab**, then **Enter** or **Space** | Personas menu | Move to a name to switch speakers, the label under it to show or hide versions, or a version to select it. |
| **Esc** | A panel, menu or Settings is open | Closes it. |
| **⌘+,** or **Ctrl+,** | Anywhere except in a dialog or the character editor | Opens Settings. On a Mac both work. If **⌘+,** opens the browser's own settings, press **Ctrl+,**. |
| **⌘F** or **Ctrl+F** | Anywhere | The browser's own Find. It searches the whole chat, not only the part on screen. |

## On a phone or tablet

Nanook works the same on a phone, with these differences:

- **The sidebar is under the chat.** Tap the two lines at the top left, or
  swipe right on the chat, and the chat slides aside. Start the swipe a
  finger's width in from the left edge, because the very edge of the screen
  belongs to the phone's own Back gesture. To close the sidebar, tap the part
  of the chat that still shows, or swipe left.
- **The + at the top of the sidebar makes a new character.** On a computer it
  is the **New character** row. Beside a character's name is when you last
  wrote to them.
- **Press and hold a character to pin, edit, archive or delete them.** The
  buttons slide out from under the name. Lift your finger and tap one, or slide
  to one and let go. To close them, tap anywhere else.
  In a chat, press and hold the picture at the top for the same buttons.
- **Press and hold a message to see its buttons.** The newest reply always
  shows its own, under its last line.
- **The chats panel and the memory panel open from the bottom.** Pull one down
  from anywhere on it to close it, or tap outside it. If the list of chats is
  scrolled, pull by the **Chats** heading. If the memory panel is scrolled,
  scroll it back to the top first, or tap outside it.
- **Settings opens as a list.** The card at the top, with the logo, **Nanook**
  and the version, opens the **About** page. Under it are the other pages.
  Beside each page's name is what it is set to now: the theme, the model, the
  prompt and how many lorebooks you have. Tap a page to open it, and tap the
  round back arrow at the top left to return to the list. On the list, the
  same arrow goes back to the chat.
- **Help sits behind a ? at the top right** on the API, Prompt, Lorebooks and
  Summaries pages. On a computer, click **Help** in the Settings sidebar.
  The phone leaves out the short notes under Storage and About. A setting
  whose value can't be saved still shows what it needs.
- **The preview buttons and Test connection are in the … menu** at the top
  right of the API and Prompt pages, with what you can do to a preset. On a
  computer they are in the Settings sidebar.
- **A picker in Settings opens from the bottom of the screen**, and so do the
  **…** and **Backup** menus. Tap a choice to pick it, or tap the
  dimmed part above the choices to close it without changing anything.
- **Long text in Settings opens full screen** when you tap it: a prompt, the
  extra request parameters and a lorebook entry's text. Tap **Done** at the
  top right to close it. **Done** only closes it: a prompt and the extra
  parameters save as you type, and a lorebook still needs its **Save**.
- **The system's Back closes what is open.** That is the swipe from the screen
  edge on an iPhone, and the back gesture or button on Android. It closes the
  sidebar, Settings, a panel or a question Nanook is asking. It does not leave
  Nanook. Inside Settings it goes back one step at a time.
- **Enter starts a new line.** Tap **Send** to send.

To open Nanook on your phone in the first place, and to install it on the Home
Screen, see [Mobile use](../README.md#mobile-use) in the README.

---

**Next:** [Themes](3-user-themes.md) explains how to change the colors, and
how to make a theme of your own.

Back to the [list of all guides](../README.md#documentation).
