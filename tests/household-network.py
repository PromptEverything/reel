"""Exercise the Windows maintenance decisions against synthetic firewall and neighbor state."""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'windows'))
import household_windows as net


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);data=root/'data/household';data.mkdir(parents=True)
        cfg={'home':{'ip':'10.23.45.2','subnet':'10.23.45.0/24','guid':'nic','router':'0200000000ff'},'install':str(root),'port':8097,'companionPort':8098,'tvPython':'test'}
        nic={'guid':'nic','ip':'10.23.45.2','index':5,'bits':24}
        rules={'Reel-HomePhones':['10.23.45.4'],net.KINDS['roku']:['10.23.45.7']}
        sample_mac='020000000001'
        neighbor=lambda ip: {'IPAddress':ip,'LinkLayerAddress':sample_mac}
        peers=[neighbor('10.23.45.9')]
        net.save(data/'approved.json',{'phones':['10.23.45.8','203.0.113.19','10.23.45.2','10.23.45.7']})
        with (patch.object(net,'ROOT',root),patch.object(net,'physical_network',return_value=(nic,net.ipaddress.ip_network('10.23.45.0/24'))),
              patch.object(net,'discover'),patch.object(net,'router_mac',return_value='0200000000ff'),patch.object(net,'ps',side_effect=lambda *a,**kw:json.dumps(peers)),
              patch.object(net,'rule',side_effect=lambda name,*_:rules.get(name)),
              patch.object(net,'set_rule',side_effect=lambda name,ips:rules.update({name:ips}))):
            # Discovery alone must never authorize a device or move a rule.
            net.network(cfg)
            assert rules[net.KINDS['roku']]==['10.23.45.7']
            net.save(data/'pins.json',{'roku':{'mac':sample_mac,'address':'10.23.45.7'}})
            net.network(cfg)
            assert rules[net.KINDS['roku']]==['10.23.45.7']
            peers[:]=[neighbor('10.23.45.7')];net.network(cfg)
            peers[:]=[neighbor('10.23.45.9')];net.network(cfg)
            assert rules['Reel-HomePhones']==['10.23.45.4','10.23.45.8']
            assert rules[net.KINDS['roku']]==['10.23.45.9']
            tracked=net.read(root/'network-status.json',{})['devices'][0]
            assert (tracked['original'],tracked['address'])==('10.23.45.7','10.23.45.9')
            net.save(data/'approved.json',{'phones':[]})
            peers[:]=[neighbor('10.23.45.8')];net.network(cfg)
            assert rules[net.KINDS['roku']]==['10.23.45.9']
            peers[:]=[neighbor('10.23.45.10'),neighbor('10.23.45.11')];net.network(cfg)
            assert rules[net.KINDS['roku']]==['10.23.45.9']
            peers[:]=[neighbor('10.23.45.7')];net.network(cfg)
            assert rules[net.KINDS['roku']]==['10.23.45.7']
        print('Verified phone scope, MAC pinning, collision handling and return to an earlier TV address.')


if __name__=='__main__':main()
