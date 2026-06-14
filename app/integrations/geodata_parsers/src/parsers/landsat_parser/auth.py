import logging
import ee


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def authenticate_and_initialize(servise_account_name: str, key_path: str):
    """Функция аунтификации в Google earth engine

    Args:
        servise_account_name (str)
        key_path (str): Путь к файлу (file.json) для аунтификации

    Raises:
        e: Неправильная аунтификация
    """
    logger.info("Аутентификация и инициализация Earth Engine...")

    try:
        credentials = ee.ServiceAccountCredentials(servise_account_name, key_path)
        ee.Initialize(
            credentials=credentials,
            opt_url='https://earthengine-highvolume.googleapis.com'
        )
        logger.info("Успешная инициализация Earth Engine.")
    except Exception as e:
        logger.exception("Ошибка при инициализации Earth Engine.")
        raise e
