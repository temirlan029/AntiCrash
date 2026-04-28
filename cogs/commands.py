import json
import discord
from discord.ext import commands


class Commands(commands.Cog):
    """Ког с командами управления ботом: whitelist, status, setlog, lockdown."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Состояние lockdown: {guild_id: {channel_id: original_overwrites}}
        self.lockdown_state: dict[int, dict[int, discord.PermissionOverwrite | None]] = {}

    def _save_config(self):
        """Сохраняет текущий конфиг в config.json."""
        with open("config.json", "w", encoding="utf-8") as f:
            json.dump(self.bot.config, f, indent=4, ensure_ascii=False)

    def _is_owner(self, user_id: int) -> bool:
        """Проверяет, является ли пользователь владельцем (в whitelist)."""
        return user_id in self.bot.config.get("whitelist", [])

    # ─────────────────────────── !whitelist ───────────────────────────

    @commands.group(name="whitelist", invoke_without_command=True)
    async def whitelist(self, ctx: commands.Context):
        """Управление whitelist. Подкоманды: add, remove, list."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для управления whitelist.")

        wl = self.bot.config.get("whitelist", [])
        if not wl:
            return await ctx.send("Whitelist пуст.")

        users = []
        for uid in wl:
            user = self.bot.get_user(uid)
            name = f"{user} (`{uid}`)" if user else f"`{uid}`"
            users.append(name)

        embed = discord.Embed(
            title="Whitelist",
            description="\n".join(users),
            color=discord.Color.blue(),
        )
        await ctx.send(embed=embed)

    @whitelist.command(name="add")
    async def whitelist_add(self, ctx: commands.Context, user: discord.User):
        """Добавляет пользователя в whitelist. Использование: !whitelist add @user."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для управления whitelist.")

        wl = self.bot.config.setdefault("whitelist", [])
        if user.id in wl:
            return await ctx.send(f"{user.mention} уже в whitelist.")

        wl.append(user.id)
        self._save_config()
        await ctx.send(f"{user.mention} добавлен в whitelist.")

    @whitelist.command(name="remove")
    async def whitelist_remove(self, ctx: commands.Context, user: discord.User):
        """Удаляет пользователя из whitelist. Использование: !whitelist remove @user."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для управления whitelist.")

        wl = self.bot.config.get("whitelist", [])
        if user.id not in wl:
            return await ctx.send(f"{user.mention} не в whitelist.")

        wl.remove(user.id)
        self._save_config()
        await ctx.send(f"{user.mention} удалён из whitelist.")

    # ─────────────────────────── !status ───────────────────────────

    @commands.command(name="status")
    async def status(self, ctx: commands.Context):
        """Показывает статус бота и защиты."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для этой команды.")

        guild = ctx.guild
        config = self.bot.config
        limits = config.get("limits", {})

        # Формируем список лимитов
        limits_text = ""
        for action, data in limits.items():
            limits_text += f"`{action}`: {data['max_actions']} за {data['period_seconds']}с\n"

        log_id = config.get("log_channel_id")
        log_text = f"<#{log_id}>" if log_id else "Не установлен"

        wl_count = len(config.get("whitelist", []))

        # Загруженные коги
        cogs_list = ", ".join(self.bot.cogs.keys())

        embed = discord.Embed(
            title="AntiCrash — Статус",
            color=discord.Color.blue(),
        )
        embed.add_field(name="Сервер", value=guild.name, inline=True)
        embed.add_field(name="Участников", value=str(guild.member_count), inline=True)
        embed.add_field(name="Пинг", value=f"{round(self.bot.latency * 1000)}мс", inline=True)
        embed.add_field(name="Лог-канал", value=log_text, inline=True)
        embed.add_field(name="Whitelist", value=f"{wl_count} пользователей", inline=True)
        embed.add_field(name="Модули", value=cogs_list or "Нет", inline=False)
        embed.add_field(name="Лимиты", value=limits_text or "Не заданы", inline=False)

        await ctx.send(embed=embed)

    # ─────────────────────────── !setlog ───────────────────────────

    @commands.command(name="setlog")
    async def setlog(self, ctx: commands.Context, channel: discord.TextChannel = None):
        """Устанавливает лог-канал. Использование: !setlog #канал."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для этой команды.")

        if channel is None:
            self.bot.config["log_channel_id"] = None
            self._save_config()
            return await ctx.send("Лог-канал сброшен.")

        self.bot.config["log_channel_id"] = channel.id
        self._save_config()
        await ctx.send(f"Лог-канал установлен: {channel.mention}")

    # ─────────────────────────── !lockdown / !unlock ───────────────────────────

    @commands.command(name="lockdown")
    async def lockdown(self, ctx: commands.Context):
        """Блокирует все текстовые каналы (запрет отправки для @everyone)."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для этой команды.")

        guild = ctx.guild
        self.lockdown_state[guild.id] = {}
        locked = 0

        await ctx.send("Начинаю lockdown сервера...")

        for channel in guild.text_channels:
            try:
                # Сохраняем текущие overwrites для @everyone
                current_ow = channel.overwrites_for(guild.default_role)
                self.lockdown_state[guild.id][channel.id] = current_ow

                # Запрещаем отправку сообщений для @everyone
                await channel.set_permissions(
                    guild.default_role,
                    send_messages=False,
                    reason="AntiCrash: Lockdown активирован",
                )
                locked += 1
            except (discord.Forbidden, discord.HTTPException):
                pass

        embed = discord.Embed(
            title="LOCKDOWN АКТИВИРОВАН",
            description=f"Заблокировано каналов: **{locked}**\nДля снятия используйте `!unlock`",
            color=discord.Color.red(),
        )
        await ctx.send(embed=embed)

    @commands.command(name="unlock")
    async def unlock(self, ctx: commands.Context):
        """Снимает lockdown — восстанавливает права во всех каналах."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для этой команды.")

        guild = ctx.guild
        saved = self.lockdown_state.get(guild.id, {})

        if not saved:
            return await ctx.send("Lockdown не был активирован.")

        unlocked = 0
        for channel in guild.text_channels:
            try:
                original_ow = saved.get(channel.id)
                if original_ow:
                    # Восстанавливаем оригинальные overwrites
                    await channel.set_permissions(
                        guild.default_role,
                        overwrite=original_ow,
                        reason="AntiCrash: Lockdown снят",
                    )
                else:
                    # Если не было сохранено — просто убираем запрет
                    await channel.set_permissions(
                        guild.default_role,
                        send_messages=None,
                        reason="AntiCrash: Lockdown снят",
                    )
                unlocked += 1
            except (discord.Forbidden, discord.HTTPException):
                pass

        self.lockdown_state.pop(guild.id, None)

        embed = discord.Embed(
            title="LOCKDOWN СНЯТ",
            description=f"Разблокировано каналов: **{unlocked}**",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # ─────────────────────────── !setlimit ───────────────────────────

    @commands.command(name="setlimit")
    async def setlimit(self, ctx: commands.Context, action: str = None, max_actions: int = None, period: int = None):
        """Настройка лимитов. Использование: !setlimit channel_delete 3 10."""
        if not self._is_owner(ctx.author.id):
            return await ctx.send("У вас нет прав для этой команды.")

        if not all([action, max_actions, period]):
            valid = ", ".join(self.bot.config.get("limits", {}).keys())
            return await ctx.send(
                f"Использование: `!setlimit <действие> <макс> <секунды>`\n"
                f"Доступные действия: `{valid}`"
            )

        limits = self.bot.config.setdefault("limits", {})
        limits[action] = {"max_actions": max_actions, "period_seconds": period}
        self._save_config()
        await ctx.send(f"Лимит `{action}` обновлён: **{max_actions}** за **{period}с**")


async def setup(bot: commands.Bot):
    """Функция для загрузки кога ботом."""
    await bot.add_cog(Commands(bot))
