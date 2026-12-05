"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from app.routers import dashboard, diagnose, dispatch_workflow, resource

ROUTERS = [dashboard, diagnose, dispatch_workflow, resource]
