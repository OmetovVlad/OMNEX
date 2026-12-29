from fastapi import APIRouter

from app.services import addons as service

router = APIRouter(prefix="/addons")
router.get("")(service.installed)
router.post("")(service.install)
router.delete("/{owner}/{name}")(service.remove)
router.put("/{owner}/{name}/settings")(service.save_settings)
router.get("/{owner}/{name}/panel")(service.panel)
router.post("/{owner}/{name}/fetch")(service.proxy)
router.get("/{owner}/{name}/storage")(service.get_storage)
router.put("/{owner}/{name}/storage")(service.put_storage)
