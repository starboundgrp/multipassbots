# Custom Games Feature - User Guide

## Overview
The custom games feature allows you (the bot owner) to create your own interactive games using Discord modals, buttons, and commands. Games can optionally award star points to players.

---

## Owner Commands

### 1. Create a Game: `/makegame`
Opens a modal where you fill in:
- **Game Name**: The display name (e.g., "Movie Guessing Game")
- **Game Description**: How the game works
- **Points Reward**: Points given for each correct answer
- **Link to Stars**: Whether correct answers award star points (yes/no)

**Example:**
```
/makegame
→ Game Name: "Movie Guessing Game"
→ Description: "Guess the movie from the plot description!"
→ Points: 3
→ Link to Stars: yes
```

### 2. Add Questions: `/addquestion <game_id>`
Opens a modal to add multiple-choice questions. Each question needs:
- **Question Text**: The question to ask
- **Correct Answer**: The right answer
- **Wrong Answer 1-3**: Three incorrect options

The game will automatically shuffle the answers when displayed.

**Example:**
```
/addquestion movie_guessing_game
→ Question: "A group of wizards battle dark forces"
→ Correct: Harry Potter
→ Wrong 1: Lord of the Rings
→ Wrong 2: Percy Jackson
→ Wrong 3: The Chronicles of Narnia
```

### 3. Delete a Game: `/deletegame <game_id>`
Removes a game and all its questions permanently.

```
/deletegame movie_guessing_game
```

---

## Player Commands

### 1. View All Games: `/listgames`
Shows all available custom games with:
- Game name
- Number of questions
- Points per correct answer
- Whether it awards star points
- Command to play it

### 2. Play a Game: `/playgame <game_id>`
Starts an interactive game session where players:
- See one question at a time
- Click buttons to select their answer
- Get immediate feedback (correct/incorrect)
- See the correct answer if they're wrong
- Earn points for correct answers (if enabled)

The game tracks:
- Correct answers
- Incorrect answers
- Points earned (if linked to stars)
- Final score and percentage

---

## Game Data Storage

Games are saved in `custom_games.json` with this structure:

```json
{
  "movie_guessing_game": {
    "name": "Movie Guessing Game",
    "description": "Guess the movie from the plot description!",
    "points": 3,
    "link_to_stars": true,
    "questions": [
      {
        "question": "A group of wizards battle dark forces",
        "correct": "Harry Potter",
        "wrong": ["Lord of the Rings", "Percy Jackson", "The Chronicles of Narnia"]
      }
    ]
  }
}
```

---

## Key Features

✅ **Owner-Only Creation**: Only the bot owner can create/edit/delete games

✅ **Multiple Choice**: All questions are multiple choice with shuffled answers

✅ **Star Points Integration**: Optional linking to the existing star points system

✅ **Session Management**: Players can only have one active game at a time

✅ **Persistent Storage**: Games are saved to JSON and persist across bot restarts

✅ **Real-Time Feedback**: Players get immediate feedback on answers

✅ **Score Tracking**: Final scores show total earned points and percentage correct

---

## Usage Tips

1. **Game Names**: Use underscores in game IDs (e.g., "movie_guessing_game")
2. **Question Balance**: Aim for at least 5-10 questions per game for better variety
3. **Points Value**: Consider how points scale with your star shop prices
4. **Star Integration**: Turn on star points linking to incentivize gameplay
5. **Description**: Write clear descriptions so players understand the game rules

---

## Example Workflow

```
1. /makegame
   ↓ Create "Editing Techniques Quiz"
   
2. /addquestion editing_techniques_quiz
   ↓ Add question about J-cuts
   
3. /addquestion editing_techniques_quiz
   ↓ Add question about crossfades
   
4. /addquestion editing_techniques_quiz
   ↓ Add question about match cuts
   
5. /listgames
   ↓ View all available games
   
6. Players use /playgame editing_techniques_quiz
   ↓ They answer questions and earn star points!
```

---

## Error Messages

- **"only the bot owner can create games!"** → Only the bot owner can use `/makegame`, `/addquestion`, `/deletegame`
- **"game 'xyz' not found"** → Game ID doesn't exist; check `/listgames` for correct ID
- **"no custom games available yet"** → No games have been created; use `/makegame` first
- **"you already have a game active!"** → Player must finish current game before starting a new one

---

## Troubleshooting

**Games won't save?**
- Check that `custom_games.json` exists in the Bot4 folder
- Ensure the bot has write permissions

**Star points not being awarded?**
- Make sure you set "Link to Stars: yes" when creating the game
- Verify the player's star points balance with `/balance`

**Questions aren't showing up?**
- Use `/addquestion` to ensure questions are properly added
- Check `/listgames` to see the question count
