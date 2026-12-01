from rest_framework.routers import DefaultRouter

from .views import StockMovementViewSet, StockViewSet

router = DefaultRouter()
router.register("stock", StockViewSet, basename="stock")
router.register("stock-movements", StockMovementViewSet, basename="stock-movement")
urlpatterns = router.urls