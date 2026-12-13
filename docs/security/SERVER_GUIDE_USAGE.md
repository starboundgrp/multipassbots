# Server Guide System Usage

The Server Guide system allows you to create customizable guide panels with embeds, buttons, and dropdown menus.

## Quick Start

### 1. Create a Server Guide

Use `/create-guide` to open a modal where you can design your guide embed:

- **Guide Name**: Unique identifier (e.g., `welcome-guide`)
- **Embed Title**: The title of your guide embed
- **Embed Description**: Main content of the guide
- **Embed Color**: Hex color code (e.g., `#2b2d31`)
- **Embed Footer**: Optional footer text

### 2. Add Buttons

Add interactive buttons to your guide:

```
/add-guide-button 
  guide_name: welcome-guide
  label: Rules
  button_id: rules_btn
  style: primary
  emoji: 📜
```

**Available button styles:**
- `primary` (blurple)
- `secondary` (gray)
- `success` (green)
- `danger` (red)

### 3. Add Dropdown Options

Add options to a dropdown menu:

```
/add-guide-dropdown
  guide_name: welcome-guide
  label: Server Rules
  option_id: rules_option
  emoji: 📜
```

### 4. Configure Component Responses

Configure what happens when users click buttons or select dropdown options:

```
/configure-component
  guide_name: welcome-guide
  component_id: rules_btn
```

This opens a modal where you can set:
- **Response Message**: Plain text message
- **Response Embed Title**: Title of the response embed
- **Response Embed Description**: Detailed information
- **Response Embed Color**: Color of the response embed

Responses are sent as ephemeral messages (only visible to the user who clicked).

### 5. Post the Guide

Post your completed guide to a channel:

```
/post-guide
  guide_name: welcome-guide
  channel: #welcome (optional, defaults to current channel)
```

## Management Commands

### View All Guides
```
/list-guides
```
Shows all server guides with component counts.

### View Guide Components
```
/view-guide-components
  guide_name: welcome-guide
```
Lists all buttons and dropdown options, showing which have responses configured.

### Remove a Component
```
/remove-guide-component
  guide_name: welcome-guide
  component_id: rules_btn
```

### Delete a Guide
```
/delete-guide
  guide_name: welcome-guide
```
Permanently deletes the guide and all its components.

## Example Use Cases

### Welcome Guide
Create a comprehensive welcome guide with buttons for:
- Server rules
- How to get roles
- Important channels
- FAQ

### Support Guide
Create a support guide with dropdown options for:
- Common issues
- How to contact staff
- Troubleshooting steps
- Resources

### Information Hub
Combine buttons and dropdowns for:
- Server information
- Event schedules
- Partnership info
- Social media links

## Tips

1. **Component IDs**: Use descriptive, unique IDs like `rules_btn`, `faq_option`, etc.
2. **Button Limits**: You can add up to 25 buttons per guide (5 rows of 5).
3. **Dropdown Limits**: You can add up to 25 options to the dropdown.
4. **Embed Formatting**: Use Discord markdown in descriptions:
   - `**bold**`
   - `*italic*`
   - `__underline__`
   - `[link text](url)`
5. **Editing**: Run `/create-guide` with the same name to update an existing guide's embed.
6. **Testing**: Post guides in a test channel first to see how they look before posting publicly.

## Permissions

All server guide commands require **Administrator** permissions.

## Example Workflow

```
1. /create-guide
   - Name: welcome-guide
   - Title: Welcome to Our Server! 🌟
   - Description: Click the buttons below to learn more...
   - Color: #5865f2

2. /add-guide-button guide_name:welcome-guide label:Rules button_id:rules style:primary emoji:📜

3. /add-guide-button guide_name:welcome-guide label:Get Roles button_id:roles style:success emoji:🎭

4. /add-guide-dropdown guide_name:welcome-guide label:FAQ option_id:faq emoji:❓

5. /configure-component guide_name:welcome-guide component_id:rules
   - Configure response with rule information

6. /configure-component guide_name:welcome-guide component_id:roles
   - Configure response with role information

7. /configure-component guide_name:welcome-guide component_id:faq
   - Configure response with FAQ answers

8. /post-guide guide_name:welcome-guide channel:#welcome
```

## Troubleshooting

**Button ID already exists**: Each component ID must be unique. Use descriptive names.

**Component not found**: Make sure you're using the exact component_id you specified when creating it.

**No response configured**: Run `/configure-component` to set up what happens when the component is clicked.

**Guide not found**: Check the guide name spelling with `/list-guides`.
