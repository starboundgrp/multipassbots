import discord
from discord.ext import commands
from discord import app_commands

# One-time design fees; hosting is billed separately where applicable.
CARRD_TIERS = {
    "free": {
        "name": "Free Carrd", "description": "Basic carrd with essential features",
        "features": ["1 page", "free carrd features only", "no custom code",
                     "carrd.co domain only", "up to 2 free revisions",
                     '\"made by viluna\" branding is required',
                     "client-hosted by default; viluna hosting is $2/month"],
        "cost": "$0", "price": "0.00",
    },
    "pro lite": {
        "name": "Pro Lite", "description": "Enhanced carrd with more customization",
        "features": ["features supported by Carrd Pro Lite", "optional viluna hosting: $2/month"],
        "cost": "$2.25", "price": "2.25",
    },
    "pro standard": {
        "name": "Pro Standard", "description": "Enhanced carrd with more customization",
        "features": ["features supported by Carrd Pro Standard", "optional viluna hosting: $2/month"],
        "cost": "$4.75", "price": "4.75",
    },
    "pro plus": {
        "name": "Pro Plus", "description": "Enhanced carrd with more customization",
        "features": ["features supported by Carrd Pro Plus", "viluna hosting at no extra charge"],
        "cost": "$12.25", "price": "12.25",
    },
}

CARRD_ADDONS = {
    "additional revision": {"cost": "$1", "applies_to": ["all"]},
    "additional page": {"cost": "$2", "applies_to": ["pro lite", "pro standard", "pro plus"]},
    "priority delivery": {"cost": "$3", "applies_to": ["all"]},
    "custom graphics": {"cost": "$3+", "applies_to": ["all"]},
    "custom code": {"cost": "$5+", "applies_to": ["pro standard", "pro plus"]},
}


def normalize_carrd_tier(value: str) -> str:
    value = " ".join(value.lower().replace("_", " ").replace("-", " ").split())
    return {"lite": "pro lite", "standard": "pro standard", "plus": "pro plus"}.get(value, value)

# Hosting options
HOSTING_OPTIONS = {
    "client": "Client-hosted (you manage the carrd account)",
    "viluna": "Viluna-hosted (we manage the carrd account)"
}

class CarrdOrderModal(discord.ui.Modal, title="carrd commission order"):
    carrd_tier = discord.ui.TextInput(
        label="carrd tier",
        placeholder="free, pro lite, pro standard, or pro plus",
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )
    
    page_count = discord.ui.TextInput(
        label="number of pages",
        placeholder="enter number (e.g., 1, 2, 3+)",
        style=discord.TextStyle.short,
        required=True,
        max_length=10
    )
    
    features_addons = discord.ui.TextInput(
        label="features or add-ons",
        placeholder="additional pages, revisions, priority delivery, custom graphics, etc.",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000
    )
    
    hosting_preference = discord.ui.TextInput(
        label="hosting preference",
        placeholder="client-hosted or viluna-hosted",
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )
    
    design_preferences = discord.ui.TextInput(
        label="design preferences",
        placeholder="colors, fonts, aesthetics, references, text, images",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1500
    )

    async def on_submit(self, interaction: discord.Interaction):
        # Validate carrd tier
        tier_input = normalize_carrd_tier(self.carrd_tier.value)
        if tier_input not in CARRD_TIERS:
            await interaction.response.send_message(
                f"invalid carrd tier '{tier_input}'. please choose from: free, pro lite, pro standard, pro plus",
                ephemeral=True
            )
            return
        
        # Validate page count
        try:
            if "+" in self.page_count.value:
                page_count = int(self.page_count.value.replace("+", ""))
            else:
                page_count = int(self.page_count.value)
        except ValueError:
            await interaction.response.send_message(
                "invalid page count. please enter a number (e.g., 1, 2, 3+)",
                ephemeral=True
            )
            return
        
        if page_count < 1:
            await interaction.response.send_message("page count must be at least 1.", ephemeral=True)
            return

        # Validate hosting
        hosting_input = self.hosting_preference.value.lower().strip().replace("-", "_").replace(" ", "_")
        valid_hosting = ["client_hosted", "viluna_hosted", "client", "viluna"]
        if hosting_input not in valid_hosting:
            await interaction.response.send_message(
                f"invalid hosting option '{hosting_input}'. please choose: client-hosted or viluna-hosted",
                ephemeral=True
            )
            return
        
        # Normalize hosting input
        if hosting_input in ["client_hosted", "client"]:
            hosting_input = "client"
        else:
            hosting_input = "viluna"
        
        # Parse requested features/add-ons
        requested_addons = []
        if self.features_addons.value:
            requested_addons = [f.strip().lower() for f in self.features_addons.value.split(',')]
        
        # Check tier compatibility and calculate costs
        tier_info = CARRD_TIERS[tier_input]
        violations, additional_costs, review_needed = self._check_tier_compatibility(
            tier_input, page_count, hosting_input, requested_addons
        )
        
        # Create order summary embed
        embed = discord.Embed(
            title="carrd commission order",
            color=0xFFB6C1 if not review_needed else 0xFEE75C,
            timestamp=interaction.created_at
        )
        
        embed.set_author(
            name=f"order from {interaction.user.display_name}",
            icon_url=interaction.user.display_avatar.url
        )
        
        # Carrd tier info
        embed.add_field(
            name="────────\ncarrd tier\n────────",
            value=f"**{tier_info['name'].lower()} ({tier_info['cost'].lower()})**\n{tier_info['description']}\n\n*includes:*\n" + 
                  "\n".join(f"• {feature}" for feature in tier_info['features']),
            inline=False
        )
        
        # Page count
        embed.add_field(
            name="pages requested",
            value=f"{self.page_count.value} page{'s' if page_count != 1 else ''}",
            inline=True
        )
        
        # Hosting
        hosting_desc = HOSTING_OPTIONS["client"] if hosting_input == "client" else HOSTING_OPTIONS["viluna"]
        embed.add_field(
            name="hosting",
            value=hosting_desc.lower(),
            inline=True
        )
        
        # Features/Add-ons
        if self.features_addons.value:
            embed.add_field(
                name="requested features & add-ons",
                value=self.features_addons.value[:1000].lower() + ("..." if len(self.features_addons.value) > 1000 else ""),
                inline=False
            )
        
        # Design preferences
        embed.add_field(
            name="────────\ndesign preferences\n────────",
            value=self.design_preferences.value[:1000].lower() + ("..." if len(self.design_preferences.value) > 1000 else ""),
            inline=False
        )
        
        # Tier violations/upgrades needed
        if violations:
            embed.add_field(
                name="tier compatibility issues",
                value="\n".join(f"• {violation.lower()}" for violation in violations),
                inline=False
            )
        
        # Additional costs
        if additional_costs:
            embed.add_field(
                name="additional costs required",
                value="\n".join(f"• {cost.lower()}" for cost in additional_costs),
                inline=False
            )
        
        # Review needed flag
        if review_needed:
            embed.add_field(
                name="review required",
                value="this order contains complex or unclear requests that need manual review.",
                inline=False
            )
        
        # Total cost calculation
        total_cost = self._calculate_total_cost(tier_input, additional_costs)
        embed.add_field(
            name="────────\nestimated total cost\n────────",
            value=total_cost,
            inline=False
        )
        
        # Footer with important notice
        embed.set_footer(
            text="all orders are subject to review and approval by viluna before work begins. this is not a commitment."
        )
        
        # Add user ID for reference
        embed.add_field(
            name="order details",
            value=f"**user id:** {interaction.user.id}\n**status:** {'pending review' if review_needed else 'submitted'}",
            inline=False
        )
        
        await interaction.response.send_message(
            "carrd commission order submitted successfully!\n\n"
            "your order has been logged and will be reviewed by viluna. "
            "please note that all orders are subject to approval before work begins.\n\n"
            f"{'your order requires review due to complexity or unclear requests.' if review_needed else ''}",
            embed=embed
        )
    
    def _check_tier_compatibility(self, tier: str, page_count: int, hosting: str, addons: list):
        """Check if the request fits the selected tier and calculate additional costs."""
        violations = []
        additional_costs = []
        review_needed = False
        
        if tier == "free" and page_count != 1:
            violations.append("free carrds include exactly 1 page; a paid tier requires review")
        if hosting == "viluna" and tier != "pro plus":
            additional_costs.append("viluna hosting: $2/month (recurring, separate from design fee)")

        # Check add-ons
        for addon in addons:
            if not addon.strip():
                continue
            if any(term in addon for term in ("hosting", "hosted")):
                continue  # Hosting preference already determines the monthly charge.
            if tier == "free" and any(term in addon for term in ("branding", "attribution")):
                violations.append('free carrds require "made by viluna" branding')
                continue
            addon_found = False
            for addon_name, addon_info in CARRD_ADDONS.items():
                if addon_name.lower() in addon or addon in addon_name.lower():
                    addon_found = True
                    # Check if addon is compatible with tier
                    if addon_info["applies_to"] != ["all"]:
                        if tier not in addon_info["applies_to"]:
                            violations.append(f"{addon_name} not available in {tier} tier")
                        else:
                            additional_costs.append(f"{addon_name}: {addon_info['cost']}")
                    else:
                        additional_costs.append(f"{addon_name}: {addon_info['cost']}")
                    break
            
            if not addon_found and addon.strip():
                review_needed = True
        
        # Check for custom code in free tier
        if tier == "free" and any("code" in addon for addon in addons):
            violations.append("free tier does not support custom code")
        
        return violations, additional_costs, review_needed or bool(violations)
    
    def _calculate_total_cost(self, tier: str, additional_costs: list) -> str:
        """Calculate the total estimated cost."""
        from decimal import Decimal
        import re
        total = Decimal(CARRD_TIERS[tier]["price"])
        recurring = []
        lower_bound = False
        for cost in additional_costs:
            if "/month" in cost:
                recurring.append(cost)
                continue
            amount = re.search(r"\$(\d+(?:\.\d+)?)", cost)
            if amount:
                total += Decimal(amount[1])
                lower_bound = lower_bound or "+" in cost
        lines = [f"one-time design total: ${total:.2f}{'+' if lower_bound else ''}"]
        lines.extend(recurring)
        if tier == "pro plus":
            lines.append("viluna hosting included at no extra charge")
        lines.append("client-hosted paid sites require the client to supply the matching Carrd plan; plan fees are separate")
        return "\n".join(lines)

class CarrdOrderCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="carrdorder", description="Submit a carrd commission order for Viluna")
    async def carrdorder_command(self, interaction: discord.Interaction):
        """
        Carrd commission order assistant for Viluna.
        Helps users submit detailed carrd commission requests with all necessary information.
        """
        modal = CarrdOrderModal()
        await interaction.response.send_modal(modal)

    @commands.command(name="carrdorder")
    async def carrdorder_prefix_command(self, ctx):
        """Submit a carrd commission order (prefix version)."""
        await ctx.send("please use the `/carrdorder` slash command to submit your order.")

    @commands.command(name="carrds")
    async def carrd_tiers_command(self, ctx):
        """Display information about available carrd tiers."""
        message = """˚　.　**FREE CARRDS**
basic carrd with essential features
・・・・・・・・・・
⤷ 1 page
⤷ free carrd features only
⤷ no custom code
⤷ carrd.co domain only
⤷ up to 2 free revisions
⤷ "made by viluna" branding is required
⤷ client-hosted by default ($2 monthly fee for me to host)

˚　.　**PRO LITE/STANDARD/PLUS**
enhanced carrd with more customization
・・・・・・・・・・
⤷ pro lite carrds: $2.25
⤷ pro standard carrds: $4.75
⤷ pro plus carrds: $12.25 (hosting at no extra charge)
⤷ optional viluna hosting for lite/standard: $2/month

Prices are one-time design fees. Client-hosted paid sites require your own matching Carrd plan."""

        await ctx.send(message)

    @commands.command(name="carrdaddons")
    async def carrd_addons_command(self, ctx):
        """Display available carrd add-ons and pricing."""
        message = """˚　.　**CARRD ADD-ONS**
・・・・・・・・・・
⤷ additional revision — $1
⤷ additional page — $2 (paid tiers, subject to review)
⤷ priority delivery — $3
⤷ custom graphics — $3+
⤷ custom code — $5+ (standard/plus, subject to plan support)
⤷ viluna hosting — $2/month for free/lite/standard; included with plus

Free carrds stay at 1 page, require branding, and do not support custom code.
Other features and branding changes need review before a price is agreed."""

        await ctx.send(message)

    @commands.command(name="carrdhosting")
    async def carrd_hosting_command(self, ctx):
        """Display carrd hosting information."""
        message = """**CARRD HOSTING OPTIONS**

˚　.　**CLIENT-HOSTED**
⤷ you manage your own Carrd account
⤷ no Viluna hosting fee
⤷ paid tiers require your own matching Carrd plan, purchased separately

˚　.　**VILUNA-HOSTED**
⤷ we manage the Carrd account
⤷ free, pro lite, pro standard: $2/month
⤷ pro plus: hosting included at no extra charge
⤷ one-time design fees: free $0 / lite $2.25 / standard $4.75 / plus $12.25"""

        await ctx.send(message)

async def setup(bot):
    await bot.add_cog(CarrdOrderCog(bot))