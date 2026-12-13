import discord
from discord.ext import commands
from discord import app_commands

# Bot tiers with their features
BOT_TIERS = {
    "starter": {
        "name": "Starter Bot (FREE)",
        "description": "small personal or community bots",
        "base_features": [
            "pfp + banner change",
            "10 auto responders", 
            "8 embeds",
            "6 stickies",
            "4 extra admin tools (honey pot, warn, ban, kick)",
            "2 modal forms"
        ]
    },
    "custom": {
        "name": "Custom Bot (1 FAVOR)", 
        "description": "personalized community bots",
        "base_features": [
            "everything in starter bot",
            "more custom commands",
            "custom bot status + bio",
            "custom moderation features", 
            "giveaway system",
            "welcome and role systems",
            "3 revisions"
        ]
    },
    "premium": {
        "name": "Premium Bot (PAID, $2 MINIMUM ADDON PRICE)",
        "description": "advanced and complex bots", 
        "base_features": [
            "everything in custom bot",
            "advanced databases ($10)",
            "shop / economy systems ($2)",
            "api integrations ($5)",
            "advanced automations ($5)",
            "modmail / ticket system ($5)",
            "custom dashboards or web panels ($10)",
            "advanced moderation systems",
            "priority queue",
            "priority support"
        ]
    }
}

# Available features and add-ons
AVAILABLE_ADDONS = {
    "basic": {
        "additional command": "1 favor per 5 commands",
        "additional revision": "1 favor", 
        "additional bot": "separate hosting agreement",
        "custom bot status/bio": "1 favor",
        "extra hosting resources": "reviewed individually",
        "priority delivery/setup": "1 favor"
    },
    "advanced": {
        "advanced databases": "$10",
        "shop / economy systems": "$2",
        "leveling system": "$2",
        "api integrations": "$5",
        "advanced automations": "$5",
        "modmail / ticket system": "$5",
        "premium hosting (no check ins/renewal)": "$2",
        "custom dashboards or web panels": "$10"
    }
}

# Hosting tiers
HOSTING_TIERS = {
    "starter": {
        "name": "Starter Hosting Plan",
        "description": "",
        "features": [
            "must renew every 2 weeks",
            "check-in required at renewal", 
            "1 favor required per renewal",
            "standard hosting resources",
            "standard priority"
        ]
    },
    "custom": {
        "name": "Custom Hosting Plan", 
        "description": "",
        "features": [
            "monthly renewal instead of bi-weekly renewal",
            "no check-in every 2 weeks",
            "1 addon per 7 additional items", 
            "2 free addons included",
            "custom hosting configurations",
            "standard priority"
        ]
    },
    "premium": {
        "name": "Premium Hosting Plan",
        "description": "unlocked through a server boost, ko-fi donation, affiliate staff, or another approved contribution",
        "features": [
            "no regular renewal required",
            "no bi-weekly check-in required",
            "2 free addons included", 
            "priority hosting support",
            "increased resource limits where available"
        ],
        "note": "BOOSTERS AND DONORS: every additional addon afterwards costs 1 ad post or 1 invite."
    },
    "no_hosting": {
        "name": "No Hosting",
        "description": "Bot files only, you handle hosting",
        "features": ["Source code", "Setup instructions", "Basic support"]
    }
}

# Payment/exchange options
EXCHANGE_OPTIONS = {
    "favor": "Community favor (server promotion, social media posts, etc.)",
    "invite": "Server invites",
    "ad_post": "Advertisement posts on social media",
    "server_boost": "Discord server boosts",
    "kofi_donation": "Ko-fi donation",
    "payment": "Direct payment (PayPal, etc.)",
    "other": "Other agreed arrangement"
}

class BotOrderModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="discord bot commission order")
    bot_tier = discord.ui.TextInput(
        label="bot tier",
        placeholder="starter, custom, or premium",
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )
    
    features = discord.ui.TextInput(
        label="features & add-ons",
        placeholder="list features from commission menu (e.g., moderation, economy)",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000
    )
    
    hosting_tier = discord.ui.TextInput(
        label="hosting tier",
        placeholder="starter, custom, premium, or no_hosting",
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )
    
    exchange_offer = discord.ui.TextInput(
        label="exchange offer",
        placeholder="favor, invite, ad_post, server_boost, kofi_donation, payment",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500
    )
    
    additional_details = discord.ui.TextInput(
        label="additional details",
        placeholder="specific requirements, custom commands, or design preferences",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1500
    )

    async def on_submit(self, interaction: discord.Interaction):
        # Validate bot tier
        tier_input = self.bot_tier.value.lower().strip()
        if tier_input not in BOT_TIERS:
            await interaction.response.send_message(
                f"invalid bot tier '{tier_input}'. please choose from: starter, custom, premium",
                ephemeral=True
            )
            return
        
        # Validate hosting tier
        hosting_input = self.hosting_tier.value.lower().strip().replace(" ", "_")
        if hosting_input not in HOSTING_TIERS:
            await interaction.response.send_message(
                f"invalid hosting tier '{hosting_input}'. please choose from: starter, custom, premium, no_hosting",
                ephemeral=True
            )
            return
        
        # Parse features
        requested_features = [f.strip().lower() for f in self.features.value.split(',')]
        
        # Check for unclear or unlisted features
        all_available = []
        # Add bot tier features
        for tier_info in BOT_TIERS.values():
            all_available.extend([f.lower() for f in tier_info['base_features']])
        
        # Add addon features  
        for addon_category in AVAILABLE_ADDONS.values():
            all_available.extend([f.lower() for f in addon_category.keys()])
        
        # Common feature keywords to accept
        common_features = [
            "moderation", "economy", "leveling", "music", "tickets", "automod", 
            "utility", "fun", "custom commands", "api integration", "database",
            "giveaway", "welcome", "role", "embed", "sticky", "modal", "autoresponder"
        ]
        all_available.extend(common_features)
        
        unclear_features = []
        for feature in requested_features:
            if feature and not any(available in feature or feature in available for available in all_available):
                unclear_features.append(feature)
        
        # Create order summary embed
        embed = discord.Embed(
            title="bot commission order",
            color=0xFFB6C1,
            timestamp=interaction.created_at
        )
        
        embed.set_author(
            name=f"order from {interaction.user.display_name}",
            icon_url=interaction.user.display_avatar.url
        )
        
        # Bot tier info
        tier_info = BOT_TIERS[tier_input]
        embed.add_field(
            name="────────\nbot tier\n────────",
            value=f"**{tier_info['name'].lower()}**\n{tier_info['description']}\n\n*includes:*\n" + 
                  "\n".join(f"• {feature}" for feature in tier_info['base_features']),
            inline=False
        )
        
        # Features
        embed.add_field(
            name="requested features & add-ons",
            value=self.features.value[:1000].lower() + ("..." if len(self.features.value) > 1000 else ""),
            inline=False
        )
        
        # Hosting info
        hosting_info = HOSTING_TIERS[hosting_input]
        embed.add_field(
            name="────────\nhosting tier\n────────",
            value=f"**{hosting_info['name'].lower()}**\n{hosting_info['description']}\n\n*includes:*\n" + 
                  "\n".join(f"• {feature}" for feature in hosting_info['features']),
            inline=False
        )
        
        # Exchange offer
        embed.add_field(
            name="────────\nexchange offer\n────────",
            value=self.exchange_offer.value.lower(),
            inline=False
        )
        
        # Additional details
        if self.additional_details.value:
            embed.add_field(
                name="additional details",
                value=self.additional_details.value[:1000].lower() + ("..." if len(self.additional_details.value) > 1000 else ""),
                inline=False
            )
        
        # Mark for review if unclear features
        review_needed = bool(unclear_features)
        if review_needed:
            embed.add_field(
                name="review required",
                value=f"the following features need clarification:\n" + 
                      "\n".join(f"• {feature}" for feature in unclear_features[:5]) +
                      ("\n• ..." if len(unclear_features) > 5 else ""),
                inline=False
            )
            embed.color = 0xFEE75C  # Yellow for review
        
        # Requirements estimation
        requirements_text = self._estimate_requirements(tier_input, hosting_input, requested_features)
        if requirements_text:
            embed.add_field(
                name="────────\nestimated requirements\n────────",
                value=requirements_text,
                inline=False
            )
        
        # Footer with important notice
        embed.set_footer(
            text="all orders are subject to review and approval by viluna before work begins. this is not a commitment."
        )
        
        # Add user ID for reference
        embed.add_field(
            name="────────\norder details\n────────",
            value=f"**user id:** {interaction.user.id}\n**status:** {'pending review' if review_needed else 'submitted'}",
            inline=False
        )
        
        await interaction.response.send_message(
            "bot commission order submitted successfully!\n\n"
            "your order has been logged and will be reviewed by viluna. "
            "please note that all orders are subject to approval before work begins.\n\n"
            f"{'your order requires review due to unclear features.' if review_needed else ''}",
            embed=embed
        )
    
    def _estimate_requirements(self, tier: str, hosting: str, features: list) -> str:
        """Estimate additional requirements based on order complexity."""
        requirements = []
        
        # Base requirements by tier
        if tier == "starter":
            requirements.append("• free - no payment required")
            requirements.append("• 1-2 weeks development time")
        elif tier == "custom":
            requirements.append("• 1 favor required")
            requirements.append("• 2-3 weeks development time")
            requirements.append("• 3 revisions included")
        elif tier == "premium":
            requirements.append("• paid commission ($2 minimum addon price)")
            requirements.append("• 3-5+ weeks development time")
            requirements.append("• priority queue access")
            requirements.append("• priority support included")
        
        # Addon analysis with updated pricing
        estimated_cost = 0
        advanced_features = {
            "database": 10, "advanced database": 10,
            "economy": 2, "shop": 2,
            "leveling": 2, "level": 2,
            "api": 5, "integration": 5,
            "automation": 5, "advanced automation": 5,
            "modmail": 5, "ticket": 5,
            "dashboard": 10, "web panel": 10, "panel": 10
        }
        
        for feature in features:
            feature_lower = feature.lower()
            for keyword, cost in advanced_features.items():
                if keyword in feature_lower:
                    estimated_cost += cost
                    break
        
        if estimated_cost > 0:
            requirements.append(f"• estimated addon costs: ${estimated_cost}")
        
        # Hosting requirements
        if hosting == "starter":
            requirements.append("• hosting: 1 favor per 2-week renewal")
        elif hosting == "custom": 
            requirements.append("• hosting: monthly renewals, 2 free addons")
        elif hosting == "premium":
            requirements.append("• hosting: premium hosting available for $2 (no renewals)")
        elif hosting == "no_hosting":
            requirements.append("• no hosting provided - you handle hosting")
        
        return "\n".join(requirements) if requirements else "to be determined during review"

class BotOrderCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="botorder", description="Submit a custom Discord bot commission order for Viluna")
    async def botorder_command(self, interaction: discord.Interaction):
        """
        Discord bot commission order assistant for Viluna.
        Helps users submit detailed bot commission requests with all necessary information.
        """
        modal = BotOrderModal()
        await interaction.response.send_modal(modal)

    @commands.command(name="botorder")
    async def botorder_prefix_command(self, ctx):
        """Submit a custom Discord bot commission order (prefix version)."""
        modal = BotOrderModal()
        # For prefix commands, we need to send the modal differently
        # Create a temporary interaction-like response
        class PrefixModalWrapper:
            def __init__(self, context, modal):
                self.ctx = context
                self.modal = modal
        
        # Send message prompting user to use slash command instead
        await ctx.send("please use the `/botorder` slash command to submit your order.")

    @commands.command(name="bots")
    async def show_bot_tiers(self, ctx):
        """Display information about available bot tiers."""
        message = """˚　.　**STARTER BOT (FREE)**
small personal or community bots
・・・・・・・・・・
⤷ pfp + banner change
⤷ 10 auto responders
⤷ 8 embeds
⤷ 6 stickies
⤷ 4 extra admin tools (honey pot, warn, ban, kick)
⤷ 2 modal forms

˚　.　**CUSTOM BOT (1 FAVOR)**
personalized community bots
・・・・・・・・・・
⤷ everything in starter bot
⤷ more custom commands
⤷ custom bot status + bio
⤷ custom moderation features
⤷ giveaway system
⤷ welcome and role systems
⤷ 3 revisions

˚　.　**PREMIUM BOT (PAID, $2 MINIMUM ADDON PRICE)**
advanced and complex bots
・・・・・・・・・・
⤷ everything in custom bot
⤷ advanced databases ($10)
⤷ shop / economy systems ($2)
⤷ api integrations ($5)
⤷ advanced automations ($5)
⤷ modmail / ticket system ($5)
⤷ custom dashboards or web panels ($10)
⤷ advanced moderation systems
⤷ priority queue
⤷ priority support"""
        
        await ctx.send(message)

    @commands.command(name="addons")
    async def show_bot_addons(self, ctx):
        """Display available bot add-ons."""
        message = """˚　.　**ADDONS:**
・・・・・・・・・・

**BASIC:**
⤷ additional command — 1 favor per 5 commands
⤷ additional revision — 1 favor
⤷ additional bot — separate hosting agreement
⤷ custom bot status/bio — 1 favor
⤷ extra hosting resources — reviewed individually
⤷ priority delivery/setup — 1 favor

**ADVANCED:**
⤷ advanced databases — $10
⤷ shop / economy systems — $2
⤷ leveling system — $2
⤷ api integrations — $5
⤷ advanced automations — $5
⤷ modmail / ticket system — $5
⤷ premium hosting (no check ins/renewal) — $2
⤷ custom dashboards or web panels — $10"""
        
        await ctx.send(message)

    @commands.command(name="hosting")
    async def hosting_tiers_command(self, ctx):
        """Display hosting tier information."""
        message = """**HOSTING OPTIONS :**

˚　.　**STARTER HOSTING PLAN**
・・・・・・・・・・
⤷ must renew every 2 weeks
⤷ check-in required at renewal
⤷ 1 favor required per renewal
⤷ standard hosting resources
⤷ standard priority

˚　.　**CUSTOM HOSTING PLAN**
・・・・・・・・・・
⤷ monthly renewal instead of bi-weekly renewal
⤷ no check-in every 2 weeks
⤷ 1 addon per 7 additional items
⤷ 2 free addons included
⤷ custom hosting configurations
⤷ standard priority

˚　.　**PREMIUM HOSTING PLAN**
unlocked through a server boost, ko-fi donation, affiliate staff, or another approved contribution
・・・・・・・・・・
⤷ no regular renewal required
⤷ no bi-weekly check-in required
⤷ 2 free addons included
⤷ priority hosting support
⤷ increased resource limits where available

**BOOSTERS AND DONORS:** every additional addon afterwards costs 1 ad post or 1 invite."""
        
        await ctx.send(message)

async def setup(bot):
    await bot.add_cog(BotOrderCog(bot))