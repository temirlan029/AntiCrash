import time
import discord
from discord.ext import commands
from collections import defaultdict


class AntiNuke(commands.Cog):
    """Ког для защиты от нюка — массовое создание каналов, ролей, выдача опасных прав."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Кэш действий: {action_type: {user_id: [timestamp, ...]}}
        self.action_cache: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))

    # Опасные права, при выдаче которых бот реагирует
    DANGEROUS_PERMISSIONS = (
        "administrator",
        "ban_members",
        "kick_members",
        "manage_guild",
        "manage_channels",
        "manage_roles",
        "manage_webhooks",
        "mention_everyone",
    )

    def _get_limit(self, action_type: str) -> tuple[int, int]:
        """Возвращает (max_actions, period_seconds) для данного типа действия."""
        limits = self.bot.config.get("limits", {})
        action_limits = limits.get(action_type, {"max_actions": 3, "period_seconds": 10})
        return action_limits["max_actions"], action_limits["period_seconds"]

    def _is_whitelisted(self, user_id: int) -> bool:
        """Проверяет, находится ли пользователь в whitelist."""
        return user_id in self.bot.config.get("whitelist", [])

    def _record_action(self, action_type: str, user_id: int) -> bool:
        """Записывает действие и возвращает True при превышении лимита."""
        max_actions, period = self._get_limit(action_type)
        now = time.time()
        self.action_cache[action_type][user_id] = [
            ts for ts in self.action_cache[action_type][user_id] if now - ts < period
        ]
        self.action_cache[action_type][user_id].append(now)
        count = len(self.action_cache[action_type][user_id])
        print(f"[AntiNuke] {action_type} от {user_id}: {count}/{max_actions} за {period}с")
        return count >= max_actions

    def _can_moderate(self, guild: discord.Guild, target: discord.Member) -> bool:
        """Проверяет, может ли бот наказать целевого участника по иерархии."""
        bot_member = guild.me
        if bot_member is None:
            return False
        return target.top_role < bot_member.top_role

    async def _get_action_author(self, guild: discord.Guild, action: discord.AuditLogAction) -> discord.Member | None:
        """Получает автора последнего действия из Audit Log (не старше 5с)."""
        try:
            async for entry in guild.audit_logs(limit=1, action=action):
                age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                if age > 5:
                    return None
                print(f"[AntiNuke] Audit Log: {action.name} от {entry.user} ({entry.user.id})")
                return entry.user
        except discord.Forbidden:
            print("[AntiNuke] Нет прав для чтения Audit Log!")
        except discord.HTTPException as e:
            print(f"[AntiNuke] Ошибка Audit Log: {e}")
        return None

    async def _send_log(self, guild: discord.Guild, embed: discord.Embed):
        """Отправляет уведомление в канал #log-security через Logging ког."""
        logging_cog = self.bot.get_cog("Logging")
        if logging_cog:
            try:
                channel = await logging_cog.get_or_create_log_channel(guild, "security", "log-security")
                await channel.send(embed=embed)
            except Exception:
                pass

    async def _punish_user(self, guild: discord.Guild, user_id: int, reason: str):
        """Снимает все роли и банит нарушителя."""
        print(f"[AntiNuke] НАКАЗАНИЕ: {user_id} — {reason}")
        member = guild.get_member(user_id)
        if member is None:
            try:
                await guild.ban(discord.Object(id=user_id), reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                pass
            return

        if not self._can_moderate(guild, member):
            print(f"[AntiNuke] Невозможно наказать {member} — выше бота по иерархии")
            return

        # Снимаем роли
        try:
            removable = [r for r in member.roles if r != guild.default_role and r < guild.me.top_role]
            if removable:
                await member.remove_roles(*removable, reason=reason)
        except (discord.Forbidden, discord.HTTPException):
            pass

        # Баним
        try:
            await guild.ban(member, reason=reason)
            print(f"[AntiNuke] Забанен: {member}")
        except (discord.Forbidden, discord.HTTPException):
            pass

        embed = discord.Embed(
            title="AntiNuke: Пользователь наказан",
            description=f"{member.mention} (`{member.id}`) забанен.\n**Причина:** {reason}",
            color=discord.Color.dark_red(),
        )
        await self._send_log(guild, embed)

    # ─────────────────────────── Обработчики событий ───────────────────────────

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        """Отслеживает массовое создание каналов."""
        print(f"[AntiNuke] Событие: канал создан — #{channel.name}")
        guild = channel.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.channel_create)
        if user is None or (user.bot and user.id == self.bot.user.id):
            return
        if self._is_whitelisted(user.id):
            return

        exceeded = self._record_action("channel_create", user.id)
        if exceeded:
            reason = f"AntiNuke: массовое создание каналов (создан #{channel.name})"
            # Удаляем созданный канал
            try:
                await channel.delete(reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                pass
            await self._punish_user(guild, user.id, reason)

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        """Отслеживает массовое создание ролей."""
        print(f"[AntiNuke] Событие: роль создана — @{role.name}")
        guild = role.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.role_create)
        if user is None or (user.bot and user.id == self.bot.user.id):
            return
        if self._is_whitelisted(user.id):
            return

        exceeded = self._record_action("role_create", user.id)
        if exceeded:
            reason = f"AntiNuke: массовое создание ролей (создана @{role.name})"
            # Удаляем созданную роль
            try:
                await role.delete(reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                pass
            await self._punish_user(guild, user.id, reason)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        """Отслеживает выдачу опасных прав через обновление ролей."""
        guild = after.guild
        # Определяем какие опасные права были добавлены
        added_perms = []
        for perm_name in self.DANGEROUS_PERMISSIONS:
            had_before = getattr(before.permissions, perm_name, False)
            has_after = getattr(after.permissions, perm_name, False)
            if not had_before and has_after:
                added_perms.append(perm_name)

        if not added_perms:
            return

        print(f"[AntiNuke] Событие: опасные права добавлены к @{after.name}: {added_perms}")
        user = await self._get_action_author(guild, discord.AuditLogAction.role_update)
        if user is None or (user.bot and user.id == self.bot.user.id):
            return
        if self._is_whitelisted(user.id):
            return

        exceeded = self._record_action("dangerous_perms", user.id)
        if exceeded:
            reason = f"AntiNuke: выдача опасных прав ({', '.join(added_perms)}) роли @{after.name}"
            # Откатываем права роли
            try:
                await after.edit(permissions=before.permissions, reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                pass
            await self._punish_user(guild, user.id, reason)
        else:
            # Даже если лимит не превышен — логируем предупреждение
            embed = discord.Embed(
                title="AntiNuke: Опасные права",
                description=(
                    f"{user.mention} добавил опасные права к роли **@{after.name}**:\n"
                    f"`{', '.join(added_perms)}`"
                ),
                color=discord.Color.yellow(),
            )
            await self._send_log(guild, embed)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """Отслеживает массовый заход участников (Anti-Raid)."""
        guild = member.guild
        # Проверяем возраст аккаунта (подозрительный если < 7 дней)
        account_age = (discord.utils.utcnow() - member.created_at).total_seconds()
        is_new_account = account_age < 7 * 24 * 3600

        # Записываем join в кэш
        exceeded = self._record_action("member_join", guild.id)

        if exceeded:
            print(f"[AntiNuke] RAID DETECTED: массовый заход в {guild.name}")
            embed = discord.Embed(
                title="AntiNuke: Обнаружен рейд!",
                description=(
                    f"Массовый заход участников на сервер.\n"
                    f"Последний: {member.mention} (`{member.id}`)\n"
                    f"Возраст аккаунта: {account_age / 3600:.0f}ч"
                ),
                color=discord.Color.dark_red(),
            )
            await self._send_log(guild, embed)

        if is_new_account:
            print(f"[AntiNuke] Новый аккаунт зашёл: {member} (возраст: {account_age / 3600:.0f}ч)")


async def setup(bot: commands.Bot):
    """Функция для загрузки кога ботом."""
    await bot.add_cog(AntiNuke(bot))
