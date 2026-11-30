"""Curated, hash-pinned local weights. No arbitrary download URLs from clients."""

WEIGHTS = [('gemma4-31b',
  'ggml-org/gemma-4-31B-it-GGUF',
  '3d47a7e680fb9526dcac74335858f0f31acc9c27',
  'gemma-4-31B-it-Q4_0.gguf',
  17992313088,
  '031dc1c5fa9c5a0abbf3c39c5173fb2af65f5ac2dc2a090268561d3c72dcd834'),
 ('qwen3.8-27b',
  'unsloth/Qwen3.8-27B-GGUF',
  '4ca720788d1e01f1bff70c033e0d0028fd02e502',
  'Qwen3.8-27B-UD-Q4_K_M.gguf',
  16464440224,
  '322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482'),
 ('qwen3-coder',
  'unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF',
  'b17cb02dd882d5b6ab62fc777ad2995f19668350',
  'Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf',
  18556689568,
  'fadc3e5f8d42bf7e894a785b05082e47daee4df26680389817e2093056f088ad'),
 ('gemma4-26b-a4b',
  'ggml-org/gemma-4-26B-A4B-it-GGUF',
  '1ca99aae748b4b01f609fa51eb23682ee5f00b85',
  'gemma-4-26B-A4B-it-Q4_0.gguf',
  14618145824,
  'd208665ab1cd3a69f7a9a4bc59430e8448c8093d9b06334f566ac59d6d504a03'),
 ('gemma4-e4b',
  'ggml-org/gemma-4-E4B-it-GGUF',
  '8903cb408c7df39cde2ed15fac397e6d7be92951',
  'gemma-4-E4B-it-Q4_0.gguf',
  4590807392,
  'a555b900214b477d8880e7832e0b8925e139b0159640036b09fe472b6f2097f2')]

PROJECTORS = {
    'gemma4-31b': ('f39d380138390ea246513ff0f087352f3cfc3a1b', 'mmproj-gemma-4-31B-it-Q8_0.gguf', 809541728,
                   '8872f1dd7ba6a750a039c04b45812511f4ecf004e229420cea58c8049a970fb6'),
    'gemma4-26b-a4b': ('1ca99aae748b4b01f609fa51eb23682ee5f00b85', 'mmproj-gemma-4-26B-A4B-it-Q8_0.gguf', 806408320,
                      'cc4e855736da450bf1e162d8cccfe0ad685727d0c9e04ef7dd8d884f3121039b'),
    'gemma4-e4b': ('8903cb408c7df39cde2ed15fac397e6d7be92951', 'mmproj-gemma-4-E4B-it-Q8_0.gguf', 559874848,
                  '9257f21a0f5358204b4a612cff83fad2e56412f4f607f0049331ce60c0cf9d34'),
    'qwen3.8-27b': ('4af51b3542f775b0a8e4b310bfb3f17e01c306c9', 'mmproj-F16.gguf', 927607488,
                    'cbb841a9ee0636b2ec172f5bb8df2ea8dfeb01e90fe7c6126581d662a0b4e43e'),
}
PROFILES = {
    'gemma4-31b': ('Gemma 4 31B · Q4', 'Quality first · dense · start with 32K context on 24 GB VRAM', 'Q4_0', 24),
    'gemma4-26b-a4b': ('Gemma 4 26B-A4B · Q4', 'Faster MoE alternative · more memory headroom', 'Q4_0', 20),
    'gemma4-e4b': ('Gemma 4 E4B · Q4', 'Smaller machines · lower quality, lower memory requirements', 'Q4_0', 8),
    'qwen3.8-27b': ('Qwen3.8 27B · Q4', 'General reasoning and coding candidate · dense', 'UD-Q4_K_M', 24),
    'qwen3-coder': ('Qwen3-Coder 30B-A3B · Q4_K_M', 'Fast coding MoE · text only', 'Q4_K_M', 24),
}


def artifacts(ident):
    alias, repo, revision, filename, size, sha = next(x for x in WEIGHTS if x[0] == ident)
    result = [dict(repository=repo, revision=revision, filename=filename, size=size, sha256=sha, role='weights')]
    if alias in PROJECTORS:
        rev, name, size, sha = PROJECTORS[alias]
        result.append(dict(repository=repo, revision=rev, filename=name, size=size, sha256=sha, role='projector'))
    return result


def catalog():
    return [dict(id=alias, label=label, description=desc, quantization=quant, memory_gb=memory,
                 size=sum(x['size'] for x in artifacts(alias)), vision=alias in PROJECTORS,
                 repository=artifacts(alias)[0]['repository'])
            for alias, (label, desc, quant, memory) in PROFILES.items()]
