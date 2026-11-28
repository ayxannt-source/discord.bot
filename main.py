import asyncio
import os
import re
import discord
from discord import app_commands
from discord.ext import commands


def get_token() -> str:
    token = os.getenv("BOT_TOKEN") or os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError(
            "Missing bot token. Set BOT_TOKEN (or DISCORD_TOKEN) in your hosting environment variables."
        )
    return token


def sanitize_channel_name(username: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]", "-", username.lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    return (cleaned or "user")[:80]


class TransferUserSelect(discord.ui.UserSelect):
    def __init__(self, parent_view: "TicketControlView"):
        super().__init__(
            placeholder="Select a user to transfer this ticket to...",
            min_values=1,
            max_values=1,
        )
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.parent_view.claimed_by_id:
            await interaction.response.send_message(
                "Only the user who currently claimed this ticket can transfer it.",
                ephemeral=True,
            )
            return

        target_user = self.values[0]
        if target_user.bot:
            await interaction.response.send_message(
                "You cannot transfer a ticket to a bot.",
                ephemeral=True,
            )
            return

        if target_user.id == self.parent_view.claimed_by_id:
            await interaction.response.send_message(
                f"{target_user.mention} already owns/claims this ticket.",
                ephemeral=True,
            )
            return

        self.parent_view.claimed_by_id = target_user.id
        self.parent_view.rebuild_buttons()

        updated_embed = self.parent_view.build_ticket_embed()
        await interaction.response.edit_message(embed=updated_embed, view=self.parent_view)
        await interaction.followup.send(
            f"Ticket ownership transferred to {target_user.mention}."
        )


class TransferSelectView(discord.ui.View):
    def __init__(self, parent_view: "TicketControlView"):
        super().__init__(timeout=120)
        self.add_item(TransferUserSelect(parent_view))


class TicketControlView(discord.ui.View):
    def __init__(
        self,
        creator_id: int,
        staff_role_id: int,
        panel_name: str,
        claimed_by_id: int | None = None,
    ):
        super().__init__(timeout=None)
        self.creator_id = creator_id
        self.staff_role_id = staff_role_id
        self.panel_name = panel_name
        self.claimed_by_id = claimed_by_id
        self.is_closing = False
        self.rebuild_buttons()

    def build_ticket_embed(self) -> discord.Embed:
        claim_text = (
            f"<@{self.claimed_by_id}> (`***`)"
            if self.claimed_by_id is not None
            else "Unclaimed"
        )
        embed = discord.Embed(
            title=f"Ticket — {self.panel_name}",
            description=(
                "A staff member will assist you shortly.\n"
                "Use the controls below to claim, transfer, or close this ticket."
            ),
            color=discord.Color.green() if self.claimed_by_id else discord.Color.blurple(),
        )
        embed.add_field(name="Opened By", value=f"<@{self.creator_id}>", inline=True)
        embed.add_field(name="Claimed By", value=claim_text, inline=True)
        return embed

    def rebuild_buttons(self) -> None:
        self.clear_items()

        claim_btn = discord.ui.Button(
            label="Claim",
            style=discord.ButtonStyle.success,
            custom_id="ticket_claim_btn",
            disabled=self.claimed_by_id is not None or self.is_closing,
        )
        claim_btn.callback = self.claim_callback
        self.add_item(claim_btn)

        if self.claimed_by_id is not None:
            transfer_btn = discord.ui.Button(
                label="Transfer",
                style=discord.ButtonStyle.secondary,
                custom_id="ticket_transfer_btn",
                disabled=self.is_closing,
            )
            transfer_btn.callback = self.transfer_callback
            self.add_item(transfer_btn)

        close_btn = discord.ui.Button(
            label="Close",
            style=discord.ButtonStyle.danger,
            custom_id="ticket_close_btn",
            disabled=self.is_closing,
        )
        close_btn.callback = self.close_callback
        self.add_item(close_btn)

    async def claim_callback(self, interaction: discord.Interaction):
        if self.claimed_by_id is not None:
            await interaction.response.send_message(
                f"This ticket has already been claimed by <@{self.claimed_by_id}>.",
                ephemeral=True,
            )
            return

        self.claimed_by_id = interaction.user.id
        self.rebuild_buttons()

        await interaction.response.edit_message(
            embed=self.build_ticket_embed(),
            view=self,
        )
        await interaction.followup.send(
            f"Ticket claimed by **{interaction.user.mention}** (`***`)."
        )

    async def transfer_callback(self, interaction: discord.Interaction):
        if self.claimed_by_id is None:
            await interaction.response.send_message(
                "This ticket has not been claimed yet.",
                ephemeral=True,
            )
            return

        if interaction.user.id != self.claimed_by_id:
            await interaction.response.send_message(
                f"Only <@{self.claimed_by_id}> can transfer this ticket.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            "Choose the user you want to transfer this ticket to:",
            view=TransferSelectView(self),
            ephemeral=True,
        )

    async def close_callback(self, interaction: discord.Interaction):
        if self.is_closing:
            await interaction.response.send_message(
                "This ticket is already closing.",
                ephemeral=True,
            )
            return

        self.is_closing = True
        self.rebuild_buttons()
        await interaction.response.edit_message(view=self)

        channel = interaction.channel
        await interaction.followup.send(
            f"Ticket closed by {interaction.user.mention}. Deleting channel in 5 seconds..."
        )
        await asyncio.sleep(5)

        if isinstance(channel, discord.TextChannel):
            try:
                await channel.delete(reason=f"Ticket closed by {interaction.user}")
            except discord.Forbidden:
                pass


class TicketPanelView(discord.ui.View):
    def __init__(self, staff_role_id: int, panel_name: str, category_id: int):
        super().__init__(timeout=None)
        self.staff_role_id = staff_role_id
        self.panel_name = panel_name
        self.category_id = category_id

        open_btn = discord.ui.Button(
            label="Open Ticket",
            style=discord.ButtonStyle.primary,
            custom_id="ticket_open_btn",
        )
        open_btn.callback = self.open_ticket_callback
        self.add_item(open_btn)

    async def open_ticket_callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Tickets can only be opened inside a server.",
                ephemeral=True,
            )
            return

        category = guild.get_channel(self.category_id)
        if not isinstance(category, discord.CategoryChannel):
            await interaction.response.send_message(
                "The configured ticket category no longer exists. Please ask an administrator to run `/ticket` again.",
                ephemeral=True,
            )
            return

        staff_role = guild.get_role(self.staff_role_id)
        if staff_role is None:
            await interaction.response.send_message(
                "The configured staff role no longer exists. Please ask an administrator to run `/ticket` again.",
                ephemeral=True,
            )
            return

        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(
                view_channel=False,
                send_messages=False,
                read_message_history=False,
            ),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            staff_role: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
                manage_messages=True,
            ),
        }

        if guild.me is not None:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_permissions=True,
            )

        for member in guild.members:
            if member.guild_permissions.administrator and member.id not in (
                interaction.user.id,
                guild.me.id if guild.me else 0,
            ):
                overwrites[member] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True,
                )

        base_name = f"ticket-{sanitize_channel_name(interaction.user.name)}"
        channel_name = base_name[:100]

        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                reason=f"Ticket opened by {interaction.user} ({interaction.user.id})",
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to create channels in that category or set permissions. Please check my role permissions.",
                ephemeral=True,
            )
            return

        control_view = TicketControlView(
            creator_id=interaction.user.id,
            staff_role_id=staff_role.id,
            panel_name=self.panel_name,
        )

        welcome_content = f"{interaction.user.mention} {staff_role.mention}"
        await ticket_channel.send(
            content=welcome_content,
            embed=control_view.build_ticket_embed(),
            view=control_view,
            allowed_mentions=discord.AllowedMentions(users=True, roles=True),
        )

        await interaction.response.send_message(
            f"Your ticket has been created: {ticket_channel.mention}",
            ephemeral=True,
        )


class TicketBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        await self.tree.sync()


bot = TicketBot()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")


@bot.tree.command(
    name="ticket",
    description="Create a ticket panel in the specified channel.",
)
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    staff_role="Role that can view and handle tickets",
    panel_name="Title shown on the ticket panel",
    panel_channel="Channel where the ticket panel will be sent",
    panel_category="Category where new ticket channels will be created",
)
async def ticket_command(
    interaction: discord.Interaction,
    staff_role: discord.Role,
    panel_name: str,
    panel_channel: discord.TextChannel,
    panel_category: discord.CategoryChannel,
):
    panel_embed = discord.Embed(
        title=panel_name,
        description="Click **Open Ticket** below to create a private support ticket.",
        color=discord.Color.blurple(),
    )
    panel_embed.add_field(name="Support Team", value=staff_role.mention, inline=True)
    panel_embed.add_field(name="Category", value=panel_category.name, inline=True)

    panel_view = TicketPanelView(
        staff_role_id=staff_role.id,
        panel_name=panel_name,
        category_id=panel_category.id,
    )

    try:
        await panel_channel.send(embed=panel_embed, view=panel_view)
    except discord.Forbidden:
        await interaction.response.send_message(
            f"I don't have permission to send messages in {panel_channel.mention}.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        f"Ticket panel **{panel_name}** has been posted in {panel_channel.mention}.",
        ephemeral=True,
    )


@ticket_command.error
async def ticket_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
):
    if isinstance(error, app_commands.MissingPermissions):
        msg = "Only members with **Administrator** permissions can use `/ticket`."
    else:
        msg = f"An error occurred: {error}"

    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


if __name__ == "__main__":
    bot.run(get_token())
