# StellarPulse - 星际脉动

A smart task timer and reminder app for macOS.

## Features

- **Preset Timers** - Quick-start with preset time cards, or create custom timers
- **Subtasks** - Hover over a timer to reveal the checklist button, press Enter to add each step, and check off items without changing the countdown. Search matches both timers and their steps.
- **Task History** - Search stopped or completed tasks by name, subtask, and category. Undo a stop within five seconds, restore a paused timer with its checklist, or start a fresh interval. Drag a history entry onto Trash or hover over its row and click the bin icon. Undo immediately or restore from Trash later. Permanently deleting an entry keeps recorded focus statistics.
- **Scheduled Reminders** - Fire at a specific date and time, with daily / weekday / weekly / monthly repeats
- **Category Management** - Organize tasks by categories (study, work, exercise, etc.)
- **Statistics Dashboard** - View time distribution charts and task analytics
- **Dark Mode** - Full light/dark theme support
- **System Tray** - Runs in background with macOS menu bar icon
- **Notifications** - In-app and system notifications with alarm sounds
- **Drag & Drop** - Reorder active timer cards
- **Task Notes** - Attach notes to tasks via notebook dialog

## Requirements

- macOS 12.0+
- Python 3.10+

## Installation

1. Clone the repository:

```bash
git clone https://github.com/StellarStar255/stellar_smart_reminder_timer
cd stellar_smart_reminder_timer
```

2. Create a virtual environment (recommended):

```bash
python3 -m venv venv
source venv/bin/activate
```

3. Install dependencies:

```bash
pip install -r requirements.txt

pip install torch torchvision transformers
```

## Usage

Start the application:

```bash
python main.py
```

### Basic Operations

- **Start a timer** - Click a preset button at the top, or click "+ Custom" to create your own
- **Pause / Resume** - Click the pause button on a running timer card
- **Category filter** - Use the left sidebar to filter tasks by category
- **Search presets** - Type in the search box to filter preset timers
- **Dark mode** - Click the theme toggle button in the top-right corner
- **Alarm mode** - Toggle between continuous alarm and 3-beep mode

### Scheduled Reminders

Timers count down; reminders fire at a wall-clock date and time. Create one
with the "⏰ 定时提醒" toolbar button or "+ 新建提醒" in the reminder list below
the timer cards.

- **Time** - Pick any date and time, or use the shortcuts (10 分钟后, 明天 09:00, …)
- **Repeat** - 不重复 / 每天 / 工作日 / 每周 / 每月. A monthly reminder set for the
  31st falls back to the last day in shorter months without drifting there
- **Auto-start a timer** - Optionally kick off a countdown of N minutes when the
  reminder fires, filed under the category you choose
- **Snooze** - The alarm popup can postpone by 5 / 10 / 30 / 60 minutes
- **Toggle** - The 🔔 button switches a reminder off without deleting it

Reminders are compared against the system clock, so they survive app restarts
and sleep. One that came due more than 10 minutes ago — while the app was
closed — is marked 已错过 in the list instead of ringing out of the blue.

### Background Mode

Closing the main window minimizes the app to the macOS menu bar. Click the tray icon to reopen, or right-click for options:

- **Show Window** - Bring the main window back
- **Quit** - Exit the application completely

### Statistics

The dashboard at the bottom shows:

- **Running timers** - Number of active timers
- **Today's focus** - Total focus time today
- **Streak** - Consecutive active days
- **Time distribution** - Weekly time breakdown chart
- **Task stats** - Time per task with date range filters

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
