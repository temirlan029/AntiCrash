import discord
from discord.ext import commands


class Recovery(commands.Cog):
    """Ког для автоматического восстановления удалённых каналов и ролей."""

    LOG_CATEGORY_NAME = "AntiCrash Logs"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Снэпшоты каналов: {guild_id: {channel_id: channel_data}}
        self.channel_snapshots: dict[int, dict[int, dict]] = {}
        # Снэпшоты ролей: {guild_id: {role_id: role_data}}
        self.role_snapshots: dict[int, dict[int, dict]] = {}

    def _is_log_channel(self, channel: discord.abc.GuildChannel) -> bool:
        """Проверяет, является ли канал частью системы логирования."""
        category = getattr(channel, "category", None)
        if category and category.name == self.LOG_CATEGORY_NAME:
            return True
        if isinstance(channel, discord.CategoryChannel) and channel.name == self.LOG_CATEGORY_NAME:
            return True
        return False

    def _is_whitelisted(self, user_id: int) -> bool:
        """Проверяет, находится ли пользователь в whitelist."""
        return user_id in self.bot.config.get("whitelist", [])

    async def _get_action_author(self, guild: discord.Guild, action: discord.AuditLogAction) -> discord.Member | None:
        """Получает автора последнего действия из Audit Log (не старше 5с)."""
        try:
            async for entry in guild.audit_logs(limit=1, action=action):
                age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                if age > 5:
                    return None
                return entry.user
        except (discord.Forbidden, discord.HTTPException):
            pass
        return None

    def _snapshot_channel(self, channel: discord.abc.GuildChannel):
        """Сохраняет снэпшот канала для возможного восстановления."""
        try:
            # Поддерживаем только текстовые, голосовые и категории
            if not isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.CategoryChannel)):
                return

            # Игнорируем каналы системы логирования
            if self._is_log_channel(channel):
                return

            guild_id = channel.guild.id
            self.channel_snapshots.setdefault(guild_id, {})

            data = {
                "name": channel.name,
                "type": channel.type,
                "position": channel.position,
                "category_id": getattr(channel, "category_id", None),
                "overwrites": {},
            }

            # Сохраняем overwrites
            for target, overwrite in channel.overwrites.items():
                pair = overwrite.pair()
                data["overwrites"][str(target.id)] = {
                    "type": "role" if isinstance(target, discord.Role) else "member",
                    "allow": pair[0].value,
                    "deny": pair[1].value,
                }

            # Специфичные данные для текстовых каналов
            if isinstance(channel, discord.TextChannel):
                data["topic"] = channel.topic
                data["slowmode_delay"] = channel.slowmode_delay
                data["nsfw"] = channel.is_nsfw()

            # Специфичные данные для голосовых каналов
            if isinstance(channel, discord.VoiceChannel):
                data["bitrate"] = channel.bitrate
                data["user_limit"] = channel.user_limit

            self.channel_snapshots[guild_id][channel.id] = data
        except Exception as e:
            print(f"[Recovery] Ошибка снэпшота канала {channel.name}: {e}")

    def _snapshot_role(self, role: discord.Role):
        """Сохраняет снэпшот роли для возможного восстановления."""
        try:
            guild_id = role.guild.id
            self.role_snapshots.setdefault(guild_id, {})

            # Пропускаем @everyone и управляемые роли (ботов, интеграций)
            if role == role.guild.default_role or role.managed:
                return

            data = {
                "name": role.name,
                "color": role.color.value,
                "hoist": role.hoist,
                "mentionable": role.mentionable,
                "permissions": role.permissions.value,
                "position": role.position,
            }
            self.role_snapshots[guild_id][role.id] = data
        except Exception as e:
            print(f"[Recovery] Ошибка снэпшота роли {role.name}: {e}")

    async def _restore_channel(self, guild: discord.Guild, channel_data: dict):
        """Восстанавливает канал из снэпшота."""
        try:
            # Находим категорию если была
            category = None
            if channel_data["category_id"]:
                category = guild.get_channel(channel_data["category_id"])

            # Восстанавливаем overwrites
            overwrites = {}
            for target_id, ow_data in channel_data["overwrites"].items():
                target_id = int(target_id)
                if ow_data["type"] == "role":
                    target = guild.get_role(target_id)
                else:
                    target = guild.get_member(target_id)
                if target:
                    overwrites[target] = discord.PermissionOverwrite.from_pair(
                        discord.Permissions(ow_data["allow"]),
                        discord.Permissions(ow_data["deny"]),
                    )

            ch_type = channel_data["type"]

            if ch_type == discord.ChannelType.text:
                restored = await guild.create_text_channel(
                    name=channel_data["name"],
                    category=category,
                    topic=channel_data.get("topic"),
                    slowmode_delay=channel_data.get("slowmode_delay", 0),
                    nsfw=channel_data.get("nsfw", False),
                    overwrites=overwrites,
                    reason="AntiCrash Recovery: восстановление удалённого канала",
                )
            elif ch_type == discord.ChannelType.voice:
                restored = await guild.create_voice_channel(
                    name=channel_data["name"],
                    category=category,
                    bitrate=channel_data.get("bitrate", 64000),
                    user_limit=channel_data.get("user_limit", 0),
                    overwrites=overwrites,
                    reason="AntiCrash Recovery: восстановление удалённого канала",
                )
            elif ch_type == discord.ChannelType.category:
                restored = await guild.create_category(
                    name=channel_data["name"],
                    overwrites=overwrites,
                    reason="AntiCrash Recovery: восстановление удалённой категории",
                )
            else:
                print(f"[Recovery] Неподдерживаемый тип канала: {ch_type}")
                return None

            print(f"[Recovery] Канал #{channel_data['name']} восстановлен!")
            return restored

        except discord.Forbidden:
            print(f"[Recovery] Нет прав для восстановления канала #{channel_data['name']}")
        except discord.HTTPException as e:
            print(f"[Recovery] Ошибка при восстановлении канала: {e}")
        return None

    async def _restore_role(self, guild: discord.Guild, role_data: dict):
        """Восстанавливает роль из снэпшота."""
        try:
            restored = await guild.create_role(
                name=role_data["name"],
                color=discord.Color(role_data["color"]),
                hoist=role_data["hoist"],
                mentionable=role_data["mentionable"],
                permissions=discord.Permissions(role_data["permissions"]),
                reason="AntiCrash Recovery: восстановление удалённой роли",
            )
            print(f"[Recovery] Роль @{role_data['name']} восстановлена!")
            return restored
        except discord.Forbidden:
            print(f"[Recovery] Нет прав для восстановления роли @{role_data['name']}")
        except discord.HTTPException as e:
            print(f"[Recovery] Ошибка при восстановлении роли: {e}")
        return None

    # ─────────────────────────── Создание снэпшотов при запуске ───────────────────────────

    @commands.Cog.listener()
    async def on_ready(self):
        """При запуске бота создаём снэпшоты всех каналов и ролей."""
        for guild in self.bot.guilds:
            for channel in guild.channels:
                self._snapshot_channel(channel)
            for role in guild.roles:
                self._snapshot_role(role)
        print(f"[Recovery] Снэпшоты всех серверов загружены")

    # Обновляем снэпшоты при создании новых каналов/ролей
    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        """Сохраняет снэпшот нового канала."""
        self._snapshot_channel(channel)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        """Обновляет снэпшот при изменении канала."""
        self._snapshot_channel(after)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        """Обновляет снэпшот при изменении роли."""
        self._snapshot_role(after)

    # ─────────────────────────── Автовосстановление ───────────────────────────

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        """Восстанавливает канал если он был удалён не из whitelist."""
        # Игнорируем каналы системы логирования
        if self._is_log_channel(channel):
            return

        guild = channel.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.channel_delete)

        # Игнорируем действия самого бота и whitelisted пользователей
        if user is None or user.id == self.bot.user.id or self._is_whitelisted(user.id):
            self.channel_snapshots.get(guild.id, {}).pop(channel.id, None)
            return

        snapshot = self.channel_snapshots.get(guild.id, {}).get(channel.id)
        if snapshot:
            print(f"[Recovery] Восстанавливаем канал #{channel.name}...")
            await self._restore_channel(guild, snapshot)

        # Удаляем снэпшот
        self.channel_snapshots.get(guild.id, {}).pop(channel.id, None)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        """Восстанавливает роль если она была удалена не из whitelist."""
        guild = role.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.role_delete)

        # Восстанавливаем только если удалил не whitelisted пользователь
        if user and not self._is_whitelisted(user.id):
            snapshot = self.role_snapshots.get(guild.id, {}).get(role.id)
            if snapshot:
                print(f"[Recovery] Восстанавливаем роль @{role.name}...")
                await self._restore_role(guild, snapshot)

        # Удаляем снэпшот
        self.role_snapshots.get(guild.id, {}).pop(role.id, None)


async def setup(bot: commands.Bot):
    """Функция для загрузки кога ботом."""
    await bot.add_cog(Recovery(bot))
