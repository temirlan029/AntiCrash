import asyncio
import discord
from discord.ext import commands


class Logging(commands.Cog):
    """Ког для детального логирования всех действий на сервере в отдельной категории."""

    LOG_CATEGORY_NAME = "AntiCrash Logs"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Кэш ID лог-каналов: {guild_id: {log_type: channel_id}}
        self._log_channels: dict[int, dict[str, int]] = {}
        # Кэш категорий: {guild_id: category_id}
        self._category_cache: dict[int, int] = {}
        # Lock чтобы не создавать дубликаты при параллельных вызовах
        self._lock = asyncio.Lock()

    async def _ensure_log_category(self, guild: discord.Guild) -> discord.CategoryChannel:
        """Создаёт или находит категорию для логов."""
        # Проверяем кэш
        cached_id = self._category_cache.get(guild.id)
        if cached_id:
            cat = guild.get_channel(cached_id)
            if isinstance(cat, discord.CategoryChannel):
                return cat

        # Ищем существующую категорию
        for cat in guild.categories:
            if cat.name == self.LOG_CATEGORY_NAME:
                self._category_cache[guild.id] = cat.id
                return cat

        # Создаём новую категорию с ограниченными правами
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True),
        }
        category = await guild.create_category(
            self.LOG_CATEGORY_NAME,
            overwrites=overwrites,
            reason="AntiCrash: создание категории для логов",
        )
        self._category_cache[guild.id] = category.id
        print(f"[Logging] Создана категория '{self.LOG_CATEGORY_NAME}' в {guild.name}")
        return category

    async def get_or_create_log_channel(
        self, guild: discord.Guild, log_type: str, channel_name: str
    ) -> discord.TextChannel:
        """Получает или создаёт лог-канал в категории логов."""
        # Быстрая проверка кэша без lock
        guild_channels = self._log_channels.get(guild.id, {})
        cached_id = guild_channels.get(log_type)
        if cached_id:
            channel = guild.get_channel(cached_id)
            if isinstance(channel, discord.TextChannel):
                return channel

        # Lock чтобы не создать дубликаты
        async with self._lock:
            # Повторная проверка кэша внутри lock
            guild_channels = self._log_channels.get(guild.id, {})
            cached_id = guild_channels.get(log_type)
            if cached_id:
                channel = guild.get_channel(cached_id)
                if isinstance(channel, discord.TextChannel):
                    return channel

            # Ищем/создаём категорию
            category = await self._ensure_log_category(guild)

            # Ищем существующий канал в категории
            for ch in category.text_channels:
                if ch.name == channel_name:
                    self._log_channels.setdefault(guild.id, {})[log_type] = ch.id
                    return ch

            # Создаём новый канал
            channel = await guild.create_text_channel(
                channel_name,
                category=category,
                reason=f"AntiCrash: создание лог-канала '{channel_name}'",
            )
            self._log_channels.setdefault(guild.id, {})[log_type] = channel.id
            print(f"[Logging] Создан канал #{channel_name} в {guild.name}")
            return channel

    async def _log(self, guild: discord.Guild, log_type: str, channel_name: str, embed: discord.Embed):
        """Отправляет лог в соответствующий канал."""
        try:
            channel = await self.get_or_create_log_channel(guild, log_type, channel_name)
            await channel.send(embed=embed)
        except discord.Forbidden:
            print(f"[Logging] Нет прав для отправки в #{channel_name}")
        except discord.HTTPException as e:
            print(f"[Logging] Ошибка отправки лога: {e}")

    def _is_own_channel(self, channel: discord.abc.GuildChannel) -> bool:
        """Проверяет, является ли канал частью системы логирования (игнорируем свои каналы)."""
        category = getattr(channel, "category", None)
        if category and category.name == self.LOG_CATEGORY_NAME:
            return True
        if isinstance(channel, discord.CategoryChannel) and channel.name == self.LOG_CATEGORY_NAME:
            return True
        return False

    # ─────────────────────────── Логи каналов ───────────────────────────

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        """Логирует создание канала."""
        if self._is_own_channel(channel):
            return
        embed = discord.Embed(
            title="Канал создан",
            description=f"**#{channel.name}**\nТип: `{channel.type}`\nID: `{channel.id}`",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(channel.guild, "channels", "log-channels", embed)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        """Логирует удаление канала."""
        if self._is_own_channel(channel):
            return
        embed = discord.Embed(
            title="Канал удалён",
            description=f"**#{channel.name}**\nТип: `{channel.type}`\nID: `{channel.id}`",
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(channel.guild, "channels", "log-channels", embed)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        """Логирует изменение канала."""
        if self._is_own_channel(after):
            return
        changes = []
        if before.name != after.name:
            changes.append(f"Имя: `{before.name}` -> `{after.name}`")
        if hasattr(before, "topic") and hasattr(after, "topic"):
            if before.topic != after.topic:
                changes.append(f"Топик изменён")
        if not changes:
            return

        embed = discord.Embed(
            title="Канал изменён",
            description=f"**#{after.name}** (`{after.id}`)\n" + "\n".join(changes),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(after.guild, "channels", "log-channels", embed)

    # ─────────────────────────── Логи ролей ───────────────────────────

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        """Логирует создание роли."""
        embed = discord.Embed(
            title="Роль создана",
            description=f"**@{role.name}**\nЦвет: `{role.color}`\nID: `{role.id}`",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(role.guild, "roles", "log-roles", embed)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        """Логирует удаление роли."""
        embed = discord.Embed(
            title="Роль удалена",
            description=f"**@{role.name}**\nЦвет: `{role.color}`\nID: `{role.id}`",
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(role.guild, "roles", "log-roles", embed)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        """Логирует изменение роли."""
        changes = []
        if before.name != after.name:
            changes.append(f"Имя: `{before.name}` -> `{after.name}`")
        if before.color != after.color:
            changes.append(f"Цвет: `{before.color}` -> `{after.color}`")
        if before.permissions != after.permissions:
            changes.append("Права изменены")
        if not changes:
            return

        embed = discord.Embed(
            title="Роль изменена",
            description=f"**@{after.name}** (`{after.id}`)\n" + "\n".join(changes),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(after.guild, "roles", "log-roles", embed)

    # ─────────────────────────── Логи участников ───────────────────────────

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """Логирует вход участника на сервер."""
        account_age = (discord.utils.utcnow() - member.created_at).days
        embed = discord.Embed(
            title="Участник зашёл",
            description=(
                f"{member.mention} (`{member.id}`)\n"
                f"Аккаунт создан: {discord.utils.format_dt(member.created_at, 'R')}\n"
                f"Возраст аккаунта: **{account_age} дн.**"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        await self._log(member.guild, "members", "log-members", embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Логирует выход/кик участника."""
        roles = ", ".join([r.mention for r in member.roles if r != member.guild.default_role]) or "Нет"
        embed = discord.Embed(
            title="Участник ушёл",
            description=(
                f"{member.mention} (`{member.id}`)\n"
                f"Роли: {roles}"
            ),
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        await self._log(member.guild, "members", "log-members", embed)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        """Логирует бан участника."""
        embed = discord.Embed(
            title="Участник забанен",
            description=f"{user.mention} (`{user.id}`)",
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(guild, "members", "log-members", embed)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        """Логирует разбан участника."""
        embed = discord.Embed(
            title="Участник разбанен",
            description=f"{user.mention} (`{user.id}`)",
            color=discord.Color.teal(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(guild, "members", "log-members", embed)

    # ─────────────────────────── Логи сообщений ───────────────────────────

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        """Логирует удаление сообщений."""
        if message.author.bot or not message.guild:
            return
        content = message.content[:1024] if message.content else "*пусто*"
        embed = discord.Embed(
            title="Сообщение удалено",
            description=(
                f"**Автор:** {message.author.mention}\n"
                f"**Канал:** {message.channel.mention}\n"
                f"**Содержание:**\n{content}"
            ),
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        await self._log(message.guild, "messages", "log-messages", embed)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        """Логирует редактирование сообщений."""
        if before.author.bot or not before.guild or before.content == after.content:
            return
        embed = discord.Embed(
            title="Сообщение изменено",
            description=(
                f"**Автор:** {before.author.mention}\n"
                f"**Канал:** {before.channel.mention}\n"
                f"[Перейти к сообщению]({after.jump_url})"
            ),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Было", value=before.content[:1024] or "*пусто*", inline=False)
        embed.add_field(name="Стало", value=after.content[:1024] or "*пусто*", inline=False)
        await self._log(before.guild, "messages", "log-messages", embed)


async def setup(bot: commands.Bot):
    """Функция для загрузки кога ботом."""
    await bot.add_cog(Logging(bot))
