# Server Guide Quick Reference

## Commands

| Command | Description |
|---------|-------------|
| `/create-guide` | Create/edit a guide embed |
| `/add-guide-button` | Add a button to a guide |
| `/add-guide-dropdown` | Add a dropdown option to a guide |
| `/configure-component` | Set up button/dropdown responses |
| `/post-guide` | Post the guide to a channel |
| `/list-guides` | View all guides |
| `/view-guide-components` | View guide's components |
| `/remove-guide-component` | Remove a button/dropdown |
| `/delete-guide` | Delete a guide |

## Button Styles

- `primary` - Blurple
- `secondary` - Gray (default)
- `success` - Green
- `danger` - Red

## Limits

- **Buttons**: 25 per guide (5 rows × 5 columns)
- **Dropdown Options**: 25 per guide
- **Embed Title**: 256 characters
- **Embed Description**: 4000 characters
- **Response Description**: 4000 characters

## Component ID Format

When you create components, they're stored with these formats:
- Buttons: `guide_<guide_id>_btn_<your_button_id>`
- Dropdowns: `guide_<guide_id>_drop_<your_option_id>`

You only need to use your simple ID (e.g., `rules_btn`) when configuring or removing components.

## Response Types

All responses support:
- Plain text message (optional)
- Embed with title and description (optional)
- Custom embed color (optional)
- Ephemeral display (visible only to clicker)

## Example

```
1. /create-guide
   Name: server-info
   Title: Server Information
   Description: Learn about our server...

2. /add-guide-button
   guide_name: server-info
   label: Rules
   button_id: rules
   style: primary

3. /configure-component
   guide_name: server-info
   component_id: rules
   (Then fill in the response modal)

4. /post-guide
   guide_name: server-info
   channel: #info
```
