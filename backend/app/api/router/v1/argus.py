from fastapi import APIRouter

from app.services import argus as service

router = APIRouter(prefix="/argus")
router.get("")(service.get_status)
router.put("")(service.put_settings)
router.post("/install")(service.install)
router.post("/launch")(service.start)
router.get("/release")(service.release)
router.get("/snapshot")(service.snapshot)
router.get("/processes")(service.processes)
router.post("/processes/stop")(service.stop_process)
