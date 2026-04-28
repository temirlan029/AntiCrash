import time
import datetime
import discord
from discord.ext import commands
from collections import defaultdict


class AntiCrash(commands.Cog):
    """Ког для защиты сервера от краша (массовые удаления, баны, вебхуки)."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Кэш действий: {action_type: {user_id: [timestamp, ...]}}
        self.action_cache: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))

    def _get_limit(self, action_type: str) -> tuple[int, int]:
        """Возвращает (max_actions, period_seconds) для данного типа действия из конфига."""
        limits = self.bot.config.get("limits", {})
        action_limits = limits.get(action_type, {"max_actions": 3, "period_seconds": 10})
        return action_limits["max_actions"], action_limits["period_seconds"]

    def _is_whitelisted(self, user_id: int) -> bool:
        """Проверяет, находится ли пользователь в whitelist."""
        return user_id in self.bot.config.get("whitelist", [])

    def _record_action(self, action_type: str, user_id: int) -> bool:
        """
        Записывает действие пользователя в кэш и проверяет превышение лимита.
        Возвращает True, если лимит превышен.
        """
        max_actions, period = self._get_limit(action_type)
        now = time.time()
        timestamps = self.action_cache[action_type][user_id]

        # Очищаем устаревшие записи за пределами окна
        self.action_cache[action_type][user_id] = [
            ts for ts in timestamps if now - ts < period
        ]
        # Добавляем текущее действие
        self.action_cache[action_type][user_id].append(now)

        count = len(self.action_cache[action_type][user_id])
        print(f"[AntiCrash] {action_type} от {user_id}: {count}/{max_actions} за {period}с")

        # Проверяем превышение лимита (>= значит 3 из 3 уже срабатывает)
        return count >= max_actions

    def _can_moderate(self, guild: discord.Guild, target: discord.Member) -> bool:
        """
        Проверяет, может ли бот наказать целевого участника.
        Бот не должен пытаться наказать тех, кто выше него по иерархии.
        """
        bot_member = guild.me
        if bot_member is None:
            return False
        # Бот не может наказать участника с более высокой или равной ролью
        if target.top_role >= bot_member.top_role:
            return False
        return True

    async def _get_log_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        """Получает лог-канал для отправки уведомлений."""
        log_channel_id = self.bot.config.get("log_channel_id")
        if log_channel_id:
            channel = guild.get_channel(log_channel_id)
            if isinstance(channel, discord.TextChannel):
                return channel
        return None

    async def _send_log(self, guild: discord.Guild, embed: discord.Embed):
        """Отправляет embed-уведомление в лог-канал сервера."""
        channel = await self._get_log_channel(guild)
        if channel:
            try:
                await channel.send(embed=embed)
            except discord.Forbidden:
                print(f"[AntiCrash] Нет прав для отправки в лог-канал {channel.id}")

    async def _punish_user(self, guild: discord.Guild, user_id: int, reason: str):
        """
        Наказывает нарушителя: снимает все роли и банит.
        Перед наказанием проверяет иерархию ролей.
        """
        print(f"[AntiCrash] НАКАЗАНИЕ: {user_id} — {reason}")
        member = guild.get_member(user_id)
        if member is None:
            # Участник мог уже покинуть сервер — пробуем забанить по ID
            try:
                await guild.ban(discord.Object(id=user_id), reason=reason)
                print(f"[AntiCrash] Забанен по ID: {user_id}")
            except discord.Forbidden:
                print(f"[AntiCrash] Нет прав для бана пользователя {user_id}")
            except discord.HTTPException as e:
                print(f"[AntiCrash] Ошибка при бане пользователя {user_id}: {e}")
            return

        # Проверяем иерархию — можем ли мы наказать этого участника
        if not self._can_moderate(guild, member):
            print(f"[AntiCrash] Невозможно наказать {member} — он выше бота по иерархии.")
            embed = discord.Embed(
                title="AntiCrash: Невозможно наказать",
                description=(
                    f"Пользователь {member.mention} (`{member.id}`) превысил лимит действий, "
                    f"но его роль выше роли бота.\n**Причина:** {reason}"
                ),
                color=discord.Color.orange(),
            )
            await self._send_log(guild, embed)
            return

        # Снимаем все роли (кроме @everyone)
        try:
            removable_roles = [r for r in member.roles if r != guild.default_role and r < guild.me.top_role]
            if removable_roles:
                await member.remove_roles(*removable_roles, reason=reason)
                print(f"[AntiCrash] Сняты роли с {member}")
        except discord.Forbidden:
            print(f"[AntiCrash] Нет прав для снятия ролей с {member}")
        except discord.HTTPException as e:
            print(f"[AntiCrash] Ошибка при снятии ролей с {member}: {e}")

        # Баним нарушителя
        try:
            await guild.ban(member, reason=reason)
            print(f"[AntiCrash] Забанен: {member}")
        except discord.Forbidden:
            print(f"[AntiCrash] Нет прав для бана {member}")
        except discord.HTTPException as e:
            print(f"[AntiCrash] Ошибка при бане {member}: {e}")

        # Отправляем уведомление в лог-канал
        embed = discord.Embed(
            title="AntiCrash: Пользователь наказан",
            description=(
                f"Пользователь {member.mention} (`{member.id}`) был забанен.\n"
                f"**Причина:** {reason}"
            ),
            color=discord.Color.red(),
        )
        embed.set_footer(text=f"ID: {member.id}")
        await self._send_log(guild, embed)

    async def _get_action_author(self, guild: discord.Guild, action: discord.AuditLogAction) -> discord.Member | None:
        """
        Получает автора последнего действия из Audit Log.
        Проверяет, что запись свежая (не старше 5 секунд).
        Возвращает Member или None, если не удалось определить.
        """
        try:
            async for entry in guild.audit_logs(limit=1, action=action):
                # Проверяем что запись свежая (не старше 5 секунд)
                age = (discord.utils.utcnow() - entry.created_at).total_seconds()
                if age > 5:
                    print(f"[AntiCrash] Audit Log запись слишком старая ({age:.1f}с), пропуск")
                    return None
                print(f"[AntiCrash] Audit Log: {action.name} от {entry.user} ({entry.user.id}), возраст {age:.1f}с")
                return entry.user
        except discord.Forbidden:
            print("[AntiCrash] Нет прав для чтения Audit Log!")
        except discord.HTTPException as e:
            print(f"[AntiCrash] Ошибка при чтении Audit Log: {e}")
        return None

    # ─────────────────────────── Обработчики событий ───────────────────────────

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        """Отслеживает массовое удаление каналов."""
        print(f"[AntiCrash] Событие: канал удалён — #{channel.name}")
        guild = channel.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.channel_delete)
        if user is None or (user.bot and user.id == self.bot.user.id):
            return

        if self._is_whitelisted(user.id):
            print(f"[AntiCrash] {user} в whitelist, пропуск")
            return

        exceeded = self._record_action("channel_delete", user.id)
        if exceeded:
            reason = f"AntiCrash: массовое удаление каналов (удалён #{channel.name})"
            await self._punish_user(guild, user.id, reason)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        """Отслеживает массовое удаление ролей."""
        print(f"[AntiCrash] Событие: роль удалена — @{role.name}")
        guild = role.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.role_delete)
        if user is None or (user.bot and user.id == self.bot.user.id):
            return

        if self._is_whitelisted(user.id):
            print(f"[AntiCrash] {user} в whitelist, пропуск")
            return

        exceeded = self._record_action("role_delete", user.id)
        if exceeded:
            reason = f"AntiCrash: массовое удаление ролей (удалена @{role.name})"
            await self._punish_user(guild, user.id, reason)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        """Отслеживает массовые баны участников."""
        print(f"[AntiCrash] Событие: участник забанен — {user}")
        executor = await self._get_action_author(guild, discord.AuditLogAction.ban)
        if executor is None or (executor.bot and executor.id == self.bot.user.id):
            return

        if self._is_whitelisted(executor.id):
            print(f"[AntiCrash] {executor} в whitelist, пропуск")
            return

        exceeded = self._record_action("member_ban", executor.id)
        if exceeded:
            reason = f"AntiCrash: массовый бан участников (забанен {user})"
            await self._punish_user(guild, executor.id, reason)

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel: discord.TextChannel):
        """Отслеживает создание вредоносных вебхуков."""
        print(f"[AntiCrash] Событие: вебхуки обновлены в #{channel.name}")
        guild = channel.guild
        user = await self._get_action_author(guild, discord.AuditLogAction.webhook_create)
        if user is None or (user.bot and user.id == self.bot.user.id):
            return

        if self._is_whitelisted(user.id):
            print(f"[AntiCrash] {user} в whitelist, пропуск")
            return

        exceeded = self._record_action("webhook_create", user.id)
        if exceeded:
            reason = f"AntiCrash: массовое создание вебхуков (канал #{channel.name})"

            # Пытаемся удалить вредоносные вебхуки
            try:
                webhooks = await channel.webhooks()
                for wh in webhooks:
                    if wh.user and wh.user.id == user.id:
                        await wh.delete(reason=reason)
            except discord.Forbidden:
                print(f"[AntiCrash] Нет прав для удаления вебхуков в #{channel.name}")
            except discord.HTTPException as e:
                print(f"[AntiCrash] Ошибка при удалении вебхуков: {e}")

            await self._punish_user(guild, user.id, reason)


async def setup(bot: commands.Bot):
    """Функция для загрузки кога ботом."""
    await bot.add_cog(AntiCrash(bot))
