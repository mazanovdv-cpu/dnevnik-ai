"""ВКонтакте: публикация текста на стену тестовой группы."""

from app.channels.vk.publisher import VKPublisher, publish_approved_posts

__all__ = ["VKPublisher", "publish_approved_posts"]
