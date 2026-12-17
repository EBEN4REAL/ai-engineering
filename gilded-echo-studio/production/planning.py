"""Resource plans and cost scenarios; no provisioner and no invented market rates."""
from costs.pricing import Registry,dollars,decimal

RESOURCES={
    'research':{'class':'hosted','cpu':1,'memory_gb':2,'gpu':0},
    'script_generation':{'class':'hosted','cpu':1,'memory_gb':2,'gpu':0},
    'storyboard_generation':{'class':'cpu','cpu':2,'memory_gb':4,'gpu':0},
    'visuals':{'class':'cpu','cpu':2,'memory_gb':4,'gpu':0},
    'visual_evaluation':{'class':'hosted','cpu':2,'memory_gb':4,'gpu':0},
    'voice':{'class':'cpu','cpu':2,'memory_gb':4,'gpu':0},
    'transcription':{'class':'cpu','cpu':4,'memory_gb':8,'gpu':0},
    'render':{'class':'cpu','cpu':4,'memory_gb':8,'gpu':0},
    'thumbnail':{'class':'cpu','cpu':2,'memory_gb':2,'gpu':0},
    'shorts':{'class':'cpu','cpu':4,'memory_gb':8,'gpu':0},
    'kit':{'class':'cpu','cpu':1,'memory_gb':2,'gpu':0},
    'qa':{'class':'cpu','cpu':4,'memory_gb':4,'gpu':0},
    'image_generation':{'class':'gpu','cpu':4,'memory_gb':16,'gpu':1,'gpu_memory_gb_assumption':16},
    'video_generation':{'class':'gpu','cpu':8,'memory_gb':32,'gpu':1,'gpu_memory_gb_assumption':24}}


def infrastructure_estimate(registry=None,worker_hours=None,storage_gb=None,retention_days=30,egress_gb=None):
    registry=registry or Registry()
    compute=None if worker_hours is None else registry.cloud_quote(decimal(worker_hours)*3600)
    storage=None if storage_gb is None else registry.quote('cloud-storage','storage',{'gb_month':decimal(storage_gb)*decimal(retention_days)/30})
    egress=None if egress_gb is None else registry.quote('cloud-storage','egress',{'egress_bytes':decimal(egress_gb)*1_000_000_000})
    return {'basis':'scenario estimate, not a measured cloud production or a provisioned resource',
            'worker_hours_assumption':worker_hours,'storage_gb_assumption':storage_gb,
            'retention_days_assumption':retention_days,'egress_gb_assumption':egress_gb,
            'compute_usd':None if compute is None else dollars(compute),
            'storage_usd':None if storage is None else dollars(storage),
            'egress_usd':None if egress is None else dollars(egress),
            'known_estimate_subtotal_usd':dollars(sum(v for v in (compute,storage,egress) if v is not None)),
            'complete':all(v is not None for v in (compute,storage,egress)),
            'resource_profiles':RESOURCES,'pricing_assumptions':registry.snapshot(),
            'limitations':['Resource sizes are initial sizing assumptions, not benchmarks.',
                          'No GPU model throughput or licence suitability is claimed.',
                          'Storage uses decimal GB and a 30-day billing-month scenario.',
                          'Cold starts, idle time, API operations, licensing, support and fees must be included separately.']}
